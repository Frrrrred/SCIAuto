// Clean-room MIT Button primitive for SCIAuto Open Shell & decoupled UI modules.
import { n as react } from "./sciauto-jsx-runtime.js";

const React = react(),
  h = React.createElement;

const VARIANT_CLASSES = {
  default: "sciauto-btn sciauto-btn-default",
  secondary: "sciauto-btn sciauto-btn-secondary",
  outline: "sciauto-btn sciauto-btn-outline",
  ghost: "sciauto-btn sciauto-btn-ghost",
  destructive: "sciauto-btn sciauto-btn-destructive",
};

const SIZE_CLASSES = {
  default: "sciauto-btn-md",
  sm: "sciauto-btn-sm",
  "icon-sm": "sciauto-btn-icon-sm",
};

export function Button({
  variant = "default",
  size = "default",
  className = "",
  type = "button",
  title,
  children,
  ...rest
}) {
  const vCls = VARIANT_CLASSES[variant] || VARIANT_CLASSES.default;
  const sCls = SIZE_CLASSES[size] || SIZE_CLASSES.default;
  const merged = [vCls, sCls, className].filter(Boolean).join(" ");
  const tipProps = title && !rest["data-sciauto-tip"] ? { "data-sciauto-tip": title } : {};
  return h("button", { type, className: merged, ...tipProps, ...rest }, ...(Array.isArray(children) ? children : [children]));
}

export const t = Button;
export default Button;
