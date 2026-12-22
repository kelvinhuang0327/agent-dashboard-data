#include <ApplicationServices/ApplicationServices.h>

// Application-specific AX API. Never post to the system-wide accessibility object.
// The macOS SDK exposes this legacy AX function only to C.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static inline bool DeskSubmitToApp(AXUIElementRef app, pid_t expectedPID) {
    pid_t actual = 0;
    if (expectedPID <= 0 || AXUIElementGetPid(app, &actual) != kAXErrorSuccess ||
        actual != expectedPID) return false;
    AXError down = AXUIElementPostKeyboardEvent(app, 13, 36, true);
    AXError up = AXUIElementPostKeyboardEvent(app, 13, 36, false);
    return down == kAXErrorSuccess && up == kAXErrorSuccess;
}
#pragma clang diagnostic pop
