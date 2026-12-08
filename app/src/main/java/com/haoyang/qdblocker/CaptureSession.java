package com.haoyang.qdblocker;

final class CaptureSession {
    private CaptureSession() {}

    static boolean canReuse(int boot, int verifiedBoot, long scriptStarts, long verifiedStarts,
                            long lastContact, long now) {
        // Script events are traffic-driven. An idle session may need user confirmation.
        return boot >= 0 && boot == verifiedBoot && verifiedStarts > 0 && scriptStarts == verifiedStarts
                && lastContact > 0 && now >= lastContact && now - lastContact <= 90_000;
    }
}
