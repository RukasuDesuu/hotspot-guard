#include "sample_ring.h"

bool SampleRing::push(const TwinSample& s) {
  bool kept_all = true;
  if (count_ == kSampleRingCapacity) {
    head_ = (head_ + 1) % kSampleRingCapacity;
    ++head_seq_;
    --count_;
    ++dropped_;
    kept_all = false;
  }
  slots_[(head_ + count_) % kSampleRingCapacity] = s;
  ++count_;
  return kept_all;
}

bool SampleRing::peek(TwinSample& out, uint32_t& seq) const {
  if (count_ == 0) {
    return false;
  }
  out = slots_[head_];
  seq = head_seq_;
  return true;
}

bool SampleRing::pop_if(uint32_t seq) {
  if (count_ == 0 || seq != head_seq_) {
    return false;
  }
  head_ = (head_ + 1) % kSampleRingCapacity;
  ++head_seq_;
  --count_;
  return true;
}
