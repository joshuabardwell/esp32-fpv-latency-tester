// Raw-block encoder tests. Expected strings and CRCs come from Python's base64 and
// zlib.crc32 on the same packed bytes, which is what the host decoder uses.
#include <unity.h>

#include <string>

#include "rawblock.h"

namespace {

void collect(const char *s, size_t n, void *ctx) { static_cast<std::string *>(ctx)->append(s, n); }

}  // namespace

void setUp() {}
void tearDown() {}

void test_crc32_check_value() {
  const char *s = "123456789";
  TEST_ASSERT_EQUAL_HEX32(0xCBF43926u, lat::crc32(reinterpret_cast<const uint8_t *>(s), 9));
}

void test_three_samples_no_padding() {
  std::string out;
  lat::RawBlockEncoder e(collect, &out);
  e.add(1000, 0x123);
  e.add(1043, 0xFFF);
  e.add(1086, 0);
  e.finish();
  TEST_ASSERT_EQUAL_STRING("AAAjASsA/w8rAAAA", out.c_str());
  TEST_ASSERT_EQUAL_HEX32(0x7d7f00ddu, e.crc());
  TEST_ASSERT_EQUAL_UINT32(3, e.samples());
}

void test_one_sample_double_padding() {
  std::string out;
  lat::RawBlockEncoder e(collect, &out);
  e.add(-5000, 7);  // the first dt is 0 whatever the timestamp
  e.finish();
  TEST_ASSERT_EQUAL_STRING("AAAHAA==", out.c_str());
  TEST_ASSERT_EQUAL_HEX32(0x6e0549dbu, e.crc());
}

void test_long_gap_saturates() {
  std::string out;
  lat::RawBlockEncoder e(collect, &out);
  e.add(0, 1);
  e.add(100000, 2);  // gap > 65535 us is stored as 65535
  e.finish();
  TEST_ASSERT_EQUAL_STRING("AAABAP//AgA=", out.c_str());
  TEST_ASSERT_EQUAL_HEX32(0xfcd55c52u, e.crc());
}

void test_long_block_chunks() {
  std::string out;
  lat::RawBlockEncoder e(collect, &out);
  for (int i = 0; i < 100; ++i) e.add(i * 43, static_cast<uint16_t>((i * 37) % 4096));
  e.finish();
  TEST_ASSERT_EQUAL_UINT32(536, out.size());
  TEST_ASSERT_EQUAL_STRING("AAAAACsAJQArAEoAKwBvACsA", out.substr(0, 24).c_str());
  TEST_ASSERT_EQUAL_STRING("KwDgDSsABQ4rACoOKwBPDg==", out.substr(out.size() - 24).c_str());
  TEST_ASSERT_EQUAL_HEX32(0x471f37d1u, e.crc());
}

int runAllTests() {
  UNITY_BEGIN();
  RUN_TEST(test_crc32_check_value);
  RUN_TEST(test_three_samples_no_padding);
  RUN_TEST(test_one_sample_double_padding);
  RUN_TEST(test_long_gap_saturates);
  RUN_TEST(test_long_block_chunks);
  return UNITY_END();
}

#ifdef ARDUINO
#include <Arduino.h>
void setup() {
  delay(2000);
  runAllTests();
}
void loop() {}
#else
int main() { return runAllTests(); }
#endif
