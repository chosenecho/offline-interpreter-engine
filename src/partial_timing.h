#pragma once
#include <cstddef>

namespace offline_ai::detail {

constexpr std::size_t kEncoderBlock = 32000;  // 2 s at 16 kHz

// After a reset the decoder has no cached encoder blocks. If the overlap
// already contains a full block, keep the one-second minimum without
// postponing a nearly aligned first step by an entire extra block.
constexpr std::size_t aligned_partial_hop(std::size_t pushed, std::size_t carry, bool warm) {
    constexpr std::size_t minimum = 16000;
    const auto remaining = kEncoderBlock - (pushed + carry) % kEncoderBlock;
    if (remaining >= minimum) return remaining;
    if (!warm && pushed == 0 && carry >= kEncoderBlock) return minimum;
    return remaining + kEncoderBlock;
}

}  // namespace offline_ai::detail
