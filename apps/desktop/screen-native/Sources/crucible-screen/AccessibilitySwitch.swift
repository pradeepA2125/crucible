import ApplicationServices
import ScreenCore

/// The only place where the helper changes another app, and all it can change: the family's own
/// "build your Accessibility tree" switch. The app's answer is not used, since Electron versions
/// differ in what they report; what can be read afterwards tells.
func setAccessibilitySwitch(pid: Int32, family: AppFamily, isOn: Bool) {
    let app = AXUIElementCreateApplication(pid)
    // Setting back happens while exiting, when the desktop app waits 1.2 seconds before it kills the helper.
    if !isOn { AXUIElementSetMessagingTimeout(app, 0.25) }
    AXUIElementSetAttributeValue(app, family.switchAttribute as CFString, isOn ? kCFBooleanTrue : kCFBooleanFalse)
}
