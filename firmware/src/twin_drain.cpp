#include "twin_drain.h"

TwinDrainAction twin_drain_step(SampleRing& ring, uint32_t seq, TwinOutcome outcome) {
  if (outcome == TwinOutcome::kTransient) {
    return TwinDrainAction::kBackoff;
  }
  ring.pop_if(seq);
  return TwinDrainAction::kNext;
}

bool BacklogWatch::update(size_t backlog, uint32_t now_ms) {
  if (backlog <= kBacklogWarnThreshold) {
    high_ = false;
    warned_ = false;
    return false;
  }
  if (!high_) {
    high_ = true;
    high_since_ms_ = now_ms;
  }
  // Diferença sem sinal: sobrevive ao wrap de millis().
  if (!warned_ && now_ms - high_since_ms_ >= kBacklogWarnAfterMs) {
    warned_ = true;
    return true;
  }
  return false;
}
