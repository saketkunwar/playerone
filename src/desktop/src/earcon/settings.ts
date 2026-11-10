// Earcon settings: mute, DND and Deep Audit Earcons (Req 9.12, 9.13). Deep Audit defaults to off.

import type { EarconOptions } from "./index";

export interface EarconSettings {
  muteToggle: boolean;
  outputVolume: number;
  dndActive: boolean;
  deepAuditEarcons: boolean;
}

export const DEFAULT_EARCON_SETTINGS: Readonly<EarconSettings> = {
  muteToggle: false,
  outputVolume: 1,
  dndActive: false,
  deepAuditEarcons: false,
};

export function earconSettingsUpdate(
  s: Partial<EarconSettings>,
  mode?: string,
): Partial<Omit<EarconOptions, "play" | "stop">> {
  return mode === undefined ? { ...s } : { ...s, mode };
}
