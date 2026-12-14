// Visual Project File & Folder Picker Field wrapping ui/member-picker.js
// Eliminates forcing users to manually type relative paths across Lab, Vault, Manuscript, and Settings forms.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { FolderSvg } from "./sciauto-icons.js";
import { MemberPicker } from "../../ui/member-picker.js";

const React = react(),
  h = React.createElement;

export function ProjectPathPickerField({
  project,
  projects = [],
  request,
  mode = "file", // "file" | "folder" | "academic" | "data" | "paper" | "tex" | "typ"
  value = "",
  onChange,
  placeholder = "",
  ariaLabel = "选择工程路径",
  disabled = false,
  required = false,
  inputClassName = "min-w-0 flex-1 font-mono text-xs",
}) {
  const [open, setOpen] = React.useState(false);
  const projList = projects.length > 0 ? projects : project?.id ? [project] : [];

  return h(
    "div",
    { className: "flex items-center gap-1.5 w-full" },
    h("input", {
      "aria-label": ariaLabel,
      required,
      disabled,
      value,
      placeholder,
      onChange: (e) => onChange?.(e.target.value),
      className: inputClassName,
    }),
    h(
      Button,
      {
        type: "button",
        size: "sm",
        variant: "outline",
        disabled: disabled || !project?.id || !request,
        "data-open-member-picker": mode,
        "aria-label": `${ariaLabel}（浏览工程目录）`,
        title: mode === "folder" ? "从工程可视化选择目录" : "从工程可视化选择文件",
        onClick: () => setOpen(true),
        className: "rounded-full gap-1 shrink-0",
      },
      h(FolderSvg, { className: "size-3" }),
      mode === "folder" ? "选目录" : "选文件",
    ),
    open &&
      project?.id &&
      request &&
      h(MemberPicker, {
        projects: projList,
        project,
        request,
        mode,
        close: () => setOpen(false),
        onResource:
          mode === "folder"
            ? undefined
            : (row) => {
                onChange?.(row?.path || row?.name || "");
                setOpen(false);
              },
        done: (_pid, picked) => {
          const resolved = picked?.path ?? picked?.stagedPath ?? picked?.name ?? "";
          onChange?.(resolved);
          setOpen(false);
        },
      }),
  );
}
