#include "strata/spec/batch_suffix.hpp"
#include "strata/core/batch_rows.hpp"
#include "strata/kernels/verify_kernels.hpp"
#include "strata/kernels/qsa_select.hpp"

#include <cstdio>
#include <cstdlib>

#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "line %d: %s\n", __LINE__, #x); std::abort(); } } while (0)

int main() {
    strata::spec::BatchSuffixPolicy p;
    p.begin(1, 1, 5);
    CHECK(p.limit(127) == 7);
    for (int w : {7, 15, 23, 31}) {
        CHECK(p.fit(127, 128) == w);
        p.observe(w, w, 10);
    }
    CHECK(p.fit(127, 15) == 31);
    CHECK(p.fit(62, 128) == 31);
    CHECK(p.fit(127, 16) == 63);
    p.observe(63, 63, 12);
    CHECK(p.fit(127, 31) == 63);
    CHECK(p.fit(127, 32) == 127);
    p.observe(127, 127, 100);
    CHECK(p.fit(127, 128) == 63);
    p.observe(63, 12, 12);
    CHECK(p.limit(127) == 0);
    CHECK(!p.prefer(0, 100, 5));
    p.observe(0, 0, 12);
    CHECK(p.limit(127) == 7);
    p.begin(1, 2, 3);
    CHECK(p.limit(3) == 3 && p.prefer(3, 12, 3) && !p.prefer(3, 6, 3));
    p.observe(3, 3, 5);
    CHECK(p.fit(3, 128) == 3);
    p.begin(2, 2, 3);
    CHECK(p.limit(127) == 3);

    int slots[128] = {};
    int64_t pos[128];
    for (int i = 0; i < 128; ++i) pos[i] = 100 + i;
    CHECK(!strata::core::batch_rows_error(slots, 128, pos, 2, 128, 0, false, 8));
    CHECK(strata::core::batch_rows_error(slots, 128, pos, 2, 128, 0, true, 64));
    ++pos[127];
    CHECK(strata::core::batch_rows_error(slots, 128, pos, 2, 128, 0, false, 8));
    std::puts("batch suffix policy and 128-row layout passed");
}
