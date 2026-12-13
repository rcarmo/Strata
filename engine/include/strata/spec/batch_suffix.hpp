#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>

namespace strata::spec {

// State belongs to one admitted request. Costs compare widths only within the
// same active-slot count; the timing is for the shared verifier, not one row.
struct BatchSuffixPolicy {
    static constexpr std::array<int, 7> widths = {3, 7, 15, 23, 31, 63, 127};

    void begin(uint64_t generation, int slots, int base_limit) {
        if (generation != generation_ || slots != slots_) {
            *this = {};
            generation_ = generation;
            slots_ = slots;
        }
        if (!used_) {
            while (level_ + 1 < 3 && widths[level_] < base_limit) ++level_;
            first_ = level_;
            used_ = true;
        }
    }

    int limit(int budget) const {
        return fallback_ ? 0 : std::min({widths[level_], budget, slots_ == 1 ? 127 : 31});
    }

    int fit(int available, int match) const {
        const int cap = limit(available);
        for (size_t i = level_ + 1; i > 0; --i) {
            const int w = widths[i - 1];
            if (w <= cap && (w <= 31 || (slots_ == 1 && w <= 4 * match))) return w;
        }
        return std::min(cap, 2);
    }

    bool prefer(int offered, int match, int df2) const {
        return offered >= 2 && (offered > df2 || (offered == df2 && match >= 12));
    }

    void observe(int offered, int accepted, double ms) {
        if (!offered || accepted < offered) {
            fallback_ = offered > 0 && accepted * 2 < offered;
            level_ = first_;
            return;
        }
        const auto it = std::find(widths.begin(), widths.end(), offered);
        if (it == widths.end()) return;
        const size_t i = it - widths.begin();
        if (i < level_) level_ = std::max(i, first_);
        if (ms > 0) {
            const double rate = (1 + accepted) / ms;
            rates_[i] = rates_[i] > 0 ? 0.75 * rates_[i] + 0.25 * rate : rate;
        }
        if (i == level_ && i > first_ && rates_[i - 1] > 0 && rates_[i] > 0 && rates_[i] < 0.97 * rates_[i - 1]) {
            --level_;
            return;
        }
        if (i == level_ && i + 1 < widths.size() &&
            (rates_[i + 1] == 0 || rates_[i + 1] >= 0.97 * rates_[i])) ++level_;
    }

private:
    uint64_t generation_ = 0;
    int slots_ = 0;
    size_t level_ = 0, first_ = 0;
    bool fallback_ = false, used_ = false;
    std::array<double, widths.size()> rates_{};
};

} // namespace strata::spec
