import { t, type Locale } from "@/lib/i18n";
import type { Stack } from "@/lib/tables";

/** "Tier 1" (`live`) or "Tier 2" (`a40`, `vast`); text, never colour alone. */
export function TierBadge({ stack, locale }: { stack: Stack; locale: Locale }) {
  return (
    <span className="tier-badge">
      {t(locale, "runs.col.tier")} {stack === "live" ? "1" : "2"}
    </span>
  );
}
