package com.haoyang.qdblocker;

import org.junit.Test;
import static org.junit.Assert.*;

public final class CaptureSessionTest {
    @Test public void reusesOnlyAnObservedActiveSessionFromThisBoot() {
        assertTrue(CaptureSession.canReuse(7, 7, 9, 9, 200, 90_200));
        assertFalse(CaptureSession.canReuse(8, 7, 9, 9, 200, 201));
        assertFalse(CaptureSession.canReuse(-1, -1, 9, 9, 200, 201));
        assertFalse(CaptureSession.canReuse(7, 7, 9, 0, 200, 201));
        assertFalse(CaptureSession.canReuse(7, 7, 10, 9, 200, 201));
        assertFalse(CaptureSession.canReuse(7, 7, 9, 9, 200, 90_201));
        assertFalse(CaptureSession.canReuse(7, 7, 9, 9, 200, 199));
    }
}
