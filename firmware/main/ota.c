#include "ota.h"
#include "esp_app_format.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "miniz.h"   /* the ROM's tinfl: unpacks the update as it arrives */
#include <stdlib.h>

#define THIS_CHIP ESP_CHIP_ID_ESP32C3

static const char *TAG = "ota";
static esp_ota_handle_t s_h;
static const esp_partition_t *s_part;
static int s_open, s_checked;
static uint8_t s_hdr[14];
static uint32_t s_got;   /* bytes seen so far; only the first 14 (the image header) are kept */
#define Z_WINDOW 4096     /* the packer must use a window of 4 KB or less (zlib wbits 12) */
static tinfl_decompressor *s_inf;
static uint8_t *s_dict;
static size_t s_dict_ofs;
static uint32_t s_size, s_out;
static int s_zipped, s_zdone;

uint32_t ota_max(void)
{
    const esp_partition_t *p = esp_ota_get_next_update_partition(NULL);
    return p ? p->size : 0;
}

int ota_active(void) { return s_open; }

static void z_free(void) { free(s_inf); free(s_dict); s_inf = NULL; s_dict = NULL; }

void ota_abort(void)
{
    if (s_open) { esp_ota_abort(s_h); s_open = 0; ESP_LOGW(TAG, "update aborted"); }
    z_free();
}

int ota_begin(uint32_t size, int zipped)
{
    ota_abort();
    s_part = esp_ota_get_next_update_partition(NULL);
    if (!s_part || size == 0 || size > s_part->size) return -1;
    /* sequential writes: the flash is erased as the data arrives, so this returns at once */
    if (esp_ota_begin(s_part, OTA_WITH_SEQUENTIAL_WRITES, &s_h) != ESP_OK) return -1;
    s_open = 1; s_got = 0; s_checked = 0; s_size = size; s_out = 0; s_zipped = zipped; s_zdone = 0; s_dict_ofs = 0;
    if (zipped) {
        s_inf = malloc(sizeof *s_inf); s_dict = malloc(Z_WINDOW);
        if (!s_inf || !s_dict) { ota_abort(); return -1; }
        tinfl_init(s_inf);
    }
    ESP_LOGI(TAG, "receiving %u bytes into %s", (unsigned)size, s_part->label);
    return 0;
}

static int write_raw(const uint8_t *data, size_t n)
{
    if (!s_open) return -1;
    /* image header: magic 0xE9 at 0, chip id (u16) at 12. A wrong-chip image is refused with the first block, not after minutes. */
    for (size_t i = 0; i < n && s_got < sizeof s_hdr; i++) s_hdr[s_got++] = data[i];
    if (s_got >= sizeof s_hdr && !s_checked) {
        unsigned chip = (unsigned)s_hdr[12] | ((unsigned)s_hdr[13] << 8);
        if (s_hdr[0] != 0xE9 || chip != (unsigned)THIS_CHIP) { ESP_LOGE(TAG, "image is not for this chip"); return -1; }
        s_checked = 1;
    }
    return esp_ota_write(s_h, data, n) == ESP_OK ? 0 : -1;
}

/* Zipped input: raw deflate, fed piece by piece; what comes out goes to the flash. */
int ota_write(const uint8_t *in, size_t n)
{
    if (!s_zipped) return write_raw(in, n);
    while (n) {
        size_t in_sz = n, out_sz = Z_WINDOW - s_dict_ofs;
        tinfl_status st = tinfl_decompress(s_inf, in, &in_sz, s_dict, s_dict + s_dict_ofs, &out_sz, TINFL_FLAG_HAS_MORE_INPUT);
        in += in_sz; n -= in_sz;
        if (out_sz) {
            if (s_out + out_sz > s_size || write_raw(s_dict + s_dict_ofs, out_sz) != 0) return -1;
            s_out += (uint32_t)out_sz; s_dict_ofs = (s_dict_ofs + out_sz) & (Z_WINDOW - 1);
        }
        if (st == TINFL_STATUS_DONE) { s_zdone = 1; return n == 0 ? 0 : -1; }
        if ((int)st < 0) return -1;
        if (in_sz == 0 && out_sz == 0) break;   /* no progress: wait for more input */
    }
    return 0;
}

int ota_end(void)
{
    if (!s_open) return -1;
    s_open = 0;
    int zfail = s_zipped && !(s_zdone && s_out == s_size);   /* the packed stream must have ended exactly at the announced size */
    z_free();
    if (zfail) { esp_ota_abort(s_h); return -1; }
    if (esp_ota_end(s_h) != ESP_OK) return -1;               /* header and the SHA-256 the build appended */
    return esp_ota_set_boot_partition(s_part) == ESP_OK ? 0 : -1;
}

static void confirm_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS((uint32_t)(uintptr_t)arg));
    esp_ota_img_states_t st;
    if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY) esp_ota_mark_app_valid_cancel_rollback();
    vTaskDelete(NULL);
}
void ota_confirm_later(uint32_t delay_ms) { xTaskCreate(confirm_task, "otaok", 3072, (void *)(uintptr_t)delay_ms, 3, NULL); }
