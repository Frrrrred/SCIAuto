// Critical Node ④ Gate: 3-Fix Circuit-Breaker & Hypothesis Stop-Loss Card.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { AlertTriangleSvg } from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

export function CircuitBreakerGateCard({ circuitBreaker = null, recentToolErrors = 0, onFallbackToPlan }) {
  const tripped = Boolean(circuitBreaker?.tripped) || recentToolErrors >= 3;
  if (!tripped) return null;

  const isDualLow = Boolean(circuitBreaker?.lowDualConfidence);
  const reason =
    circuitBreaker?.reason ||
    circuitBreaker?.userMessage ||
    (isDualLow
      ? "诊断置信度低于 60%，建议切换备选方案。"
      : "连续 3 次执行异常，已暂停。");

  return h(
    "section",
    {
      "data-circuit-breaker-card": "true",
      ...(isDualLow ? { "data-dual-view-stoploss": "true" } : {}),
      className: "sciauto-rail-card flex flex-wrap items-center justify-between gap-2 border-amber-500/40 text-xs",
    },
    h(
      "span",
      { className: "inline-flex items-center gap-1.5 font-medium text-amber-500" },
      h(AlertTriangleSvg, { className: "size-3.5 shrink-0" }),
      reason,
    ),
    h(
      "div",
      { className: "flex gap-1.5" },
      isDualLow &&
        h(
          Button,
          {
            size: "sm",
            variant: "default",
            onClick: () =>
              onFallbackToPlan?.(
                "/plan 双视角诊断置信度均低于 60%，请放弃当前受阻路线并对比至少两套备选方案（写明前提假设与止损红线）。",
              ),
          },
          "切换备选方案",
        ),
      h(
        Button,
        {
          size: "sm",
          variant: "outline",
          onClick: () =>
            onFallbackToPlan?.("/plan 请分析刚才连续异常的原因并列出排查步骤。"),
        },
        "改为方案审阅",
      ),
    ),
  );
}
