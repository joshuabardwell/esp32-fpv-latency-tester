// Streaming encoder for a trial's raw samples (the `W,` line of a run).
//
// Pure C++ (no Arduino), so it is unit-tested on the PC. Each sample is packed as
// 4 bytes, little-endian: uint16 dt_us (time since the previous sample, 0 for the
// first; saturates at 65535) then uint16 adc. The packed bytes are base64-encoded
// as they arrive and handed to a sink in small chunks, so no buffer for the whole
// block is needed. crc() is the zlib / IEEE CRC-32 of the packed bytes, which the
// host checks to catch serial errors.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace lat {

// zlib-compatible CRC-32 (poly 0xEDB88320). Pass the previous result to continue.
uint32_t crc32(const uint8_t *data, size_t n, uint32_t crc = 0);

class RawBlockEncoder {
 public:
  using Sink = void (*)(const char *s, size_t n, void *ctx);

  RawBlockEncoder(Sink sink, void *ctx) : sink_(sink), ctx_(ctx) {}

  // Adds one sample; t_us is its absolute timestamp (only differences are used).
  void add(int64_t t_us, uint16_t adc);
  // Encodes any remaining bytes (with '=' padding) and flushes the sink.
  void finish();

  uint32_t crc() const { return crc_; }
  uint32_t samples() const { return n_; }

 private:
  void putByte(uint8_t b);
  void emit(char c);
  void flushOut();

  Sink sink_;
  void *ctx_;
  uint32_t crc_ = 0;
  uint32_t n_ = 0;
  int64_t last_t_ = 0;
  uint8_t tri_[3] = {0, 0, 0};
  uint8_t tri_n_ = 0;
  char out_[64];
  size_t out_n_ = 0;
};

}  // namespace lat
