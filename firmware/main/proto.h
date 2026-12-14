#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "transport.h"

void proto_init(void);
/* Feed raw bytes from a transport; complete lines are queued for the worker task. */
void proto_feed(tr_id_t tr, const uint8_t *data, size_t len);
void proto_reset(tr_id_t tr);          /* forget a half received line (a new peer took over) */
extern volatile int g_ble_mtu;

/* Firmware data written to the binary update characteristic (ble.c): 4-byte little-endian offset, then bytes. Queued here and written by a task of its own. */
bool proto_ota_bin(const uint8_t *data, size_t len);
