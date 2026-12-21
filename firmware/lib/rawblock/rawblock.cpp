#include "rawblock.h"

namespace lat {

uint32_t crc32(const uint8_t *data, size_t n, uint32_t crc) {
  crc = ~crc;
  for (size_t i = 0; i < n; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  }
  return ~crc;
}

static const char kB64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

void RawBlockEncoder::add(int64_t t_us, uint16_t adc) {
  int64_t dt = n_ == 0 ? 0 : t_us - last_t_;
  if (dt < 0) dt = 0;
  if (dt > 65535) dt = 65535;
  last_t_ = t_us;
  ++n_;
  const uint8_t bytes[4] = {static_cast<uint8_t>(dt & 0xFF), static_cast<uint8_t>(dt >> 8),
                            static_cast<uint8_t>(adc & 0xFF), static_cast<uint8_t>(adc >> 8)};
  crc_ = crc32(bytes, 4, crc_);
  for (uint8_t b : bytes) putByte(b);
}

void RawBlockEncoder::putByte(uint8_t b) {
  tri_[tri_n_++] = b;
  if (tri_n_ < 3) return;
  emit(kB64[tri_[0] >> 2]);
  emit(kB64[((tri_[0] & 0x03) << 4) | (tri_[1] >> 4)]);
  emit(kB64[((tri_[1] & 0x0F) << 2) | (tri_[2] >> 6)]);
  emit(kB64[tri_[2] & 0x3F]);
  tri_n_ = 0;
}

void RawBlockEncoder::finish() {
  if (tri_n_ == 1) {
    emit(kB64[tri_[0] >> 2]);
    emit(kB64[(tri_[0] & 0x03) << 4]);
    emit('=');
    emit('=');
  } else if (tri_n_ == 2) {
    emit(kB64[tri_[0] >> 2]);
    emit(kB64[((tri_[0] & 0x03) << 4) | (tri_[1] >> 4)]);
    emit(kB64[(tri_[1] & 0x0F) << 2]);
    emit('=');
  }
  tri_n_ = 0;
  flushOut();
}

void RawBlockEncoder::emit(char c) {
  out_[out_n_++] = c;
  if (out_n_ == sizeof(out_)) flushOut();
}

void RawBlockEncoder::flushOut() {
  if (out_n_ && sink_) sink_(out_, out_n_, ctx_);
  out_n_ = 0;
}

}  // namespace lat
