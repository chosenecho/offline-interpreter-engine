#pragma once

namespace offline_ai {
// Linux/OHOS arm64 ELF hwcaps: CRC32, LSE, FP16, SIMD FP16, RDM, dotprod, I8MM and BF16.
constexpr bool supports_kleidi(unsigned long hw, unsigned long hw2) {
    constexpr unsigned long required = (1ul<<7) | (1ul<<8) | (1ul<<9) | (1ul<<10) | (1ul<<12) | (1ul<<20);
    constexpr unsigned long required2 = (1ul<<13) | (1ul<<14);
    return (hw & required) == required && (hw2 & required2) == required2;
}
}
