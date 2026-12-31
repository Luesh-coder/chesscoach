import { useEffect, useRef, useState } from "react";
import { SETTING_LABELS, type Settings } from "../settings";

interface Props {
  settings: Settings;
  onChange: (name: keyof Settings, on: boolean) => void;
}

/** The player's on/off choices, behind a button. A click elsewhere or Escape closes it. */
export function SettingsMenu({ settings, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const press = (event: PointerEvent) => !root.current?.contains(event.target as Node) && setOpen(false);
    const key = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    window.addEventListener("pointerdown", press);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("pointerdown", press);
      window.removeEventListener("keydown", key);
    };
  }, [open]);

  return (
    <div className="settings" ref={root}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        Settings
      </button>
      {open && (
        <div className="settings-menu">
          {(Object.keys(SETTING_LABELS) as (keyof Settings)[]).map((name) => (
            <label key={name}>
              <input type="checkbox" checked={settings[name]} onChange={(e) => onChange(name, e.target.checked)} />
              {SETTING_LABELS[name]}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
