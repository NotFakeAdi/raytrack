// The top bar's light/dark switch.
//
// One press flips what is painted. The label states the ACTION ("Switch to
// light theme"), so a screen reader hears what the button will do; an
// aria-pressed on top of a label that changes would announce two things.
// Going back to "follow the system" is the admin menu's Theme select and
// Settings, the same store (lib/theme.ts). The button stays on a phone: at
// 375px the one-row bar still fits it (measured, no overflow), and a theme
// control two taps deep is not "a clear toggle".

import { Icon } from "../lib/icons";
import { useTheme } from "../lib/theme";

export default function ThemeToggle() {
  const { theme, setPref } = useTheme();
  const label = theme === "dark" ? "Switch to light theme" : "Switch to dark theme";
  return (
    <button type="button" className="theme-toggle icon-only"
            onClick={() => setPref(theme === "dark" ? "light" : "dark")}
            aria-label={label} title={label}>
      <Icon name={theme === "dark" ? "sun" : "moon"} size={16} />
    </button>
  );
}
