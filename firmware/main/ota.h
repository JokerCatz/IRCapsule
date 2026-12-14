/* Firmware update: the page sends the whole app image over the same line protocol (ota_* commands, base64 chunks), written into the
 * inactive one of two app slots. The running image is never touched until the new one has passed the SHA-256 check. A new image that
 * does not come up (no Bluetooth after OTA_CONFIRM_MS) is replaced by the previous one at the next reset (app rollback). */
#pragma once
#include <stddef.h>
#include <stdint.h>

uint32_t ota_max(void);                        /* size of the slot an update would go into, 0 = no update slot */
int ota_begin(uint32_t size, int zipped);       /* size = bytes of the image once unpacked; zipped: the data comes as raw deflate with a window of at most 4 KB. 0 ok, -1 refused */
int ota_write(const uint8_t *data, size_t n);  /* the first block must carry an image header for this chip. With zipped data it is unpacked on the way */
int ota_end(void);                             /* validates and makes it the next boot image; the caller restarts */
void ota_abort(void);
int ota_active(void);
void ota_confirm_later(uint32_t delay_ms);     /* a new image that ran this long is kept, rollback is cancelled */
