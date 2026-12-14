#include "ota.h"
#include "esp_app_format.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define THIS_CHIP ESP_CHIP_ID_ESP32C3

static const char *TAG = "ota";
static esp_ota_handle_t s_h;
static const esp_partition_t *s_part;
static int s_open, s_checked;
static uint8_t s_hdr[14];
static uint32_t s_got;   /* bytes seen so far; only the first 14 (the image header) are kept */

uint32_t ota_max(void)
{
    const esp_partition_t *p = esp_ota_get_next_update_partition(NULL);
    return p ? p->size : 0;
}

int ota_active(void) { return s_open; }

void ota_abort(void)
{
    if (s_open) { esp_ota_abort(s_h); s_open = 0; ESP_LOGW(TAG, "update aborted"); }
}

int ota_begin(uint32_t size)
{
    ota_abort();
    s_part = esp_ota_get_next_update_partition(NULL);
    if (!s_part || size == 0 || size > s_part->size) return -1;
    /* sequential writes: the flash is erased as the data arrives, so this returns at once */
    if (esp_ota_begin(s_part, OTA_WITH_SEQUENTIAL_WRITES, &s_h) != ESP_OK) return -1;
    s_open = 1; s_got = 0; s_checked = 0;
    ESP_LOGI(TAG, "receiving %u bytes into %s", (unsigned)size, s_part->label);
    return 0;
}

int ota_write(const uint8_t *data, size_t n)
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

int ota_end(void)
{
    if (!s_open) return -1;
    s_open = 0;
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
