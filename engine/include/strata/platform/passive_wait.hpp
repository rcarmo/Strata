#pragma once

#include <chrono>
#include <cstdlib>
#include <thread>

namespace strata::platform {

inline bool passive_waits() {
    static const bool enabled = [] {
        const char* v = std::getenv("STRATA_PASSIVE_WAITS");
        return v != nullptr && v[0] == '1';
    }();
    return enabled;
}

// A mapped GPU write cannot notify a host futex. Sleep between observations
// without changing the existing deadline, driver checks or release protocol.
inline void sleep_for_doorbell() {
    std::this_thread::sleep_for(std::chrono::microseconds(5));
}

} // namespace strata::platform
