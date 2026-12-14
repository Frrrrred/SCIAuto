import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React = react(),
  h = React.createElement;

function makeSvg(children, viewBox = "0 0 24 24") {
  return function SvgIcon({ className = "size-3.5 shrink-0", strokeWidth = 1.75, ...rest } = {}) {
    return h(
      "svg",
      {
        xmlns: "http://www.w3.org/2000/svg",
        viewBox,
        fill: "none",
        stroke: "currentColor",
        strokeWidth,
        strokeLinecap: "round",
        strokeLinejoin: "round",
        "aria-hidden": "true",
        className,
        ...rest,
      },
      ...children(h),
    );
  };
}

export const PlaySvg = makeSvg((c) => [c("polygon", { key: 1, points: "6 4 20 12 6 20 6 4" })]);
export const PlayAllSvg = makeSvg((c) => [
  c("polygon", { key: 1, points: "3 5 13 12 3 19 3 5" }),
  c("polygon", { key: 2, points: "13 5 22 12 13 19 13 5" }),
]);
export const StopSvg = makeSvg((c) => [c("rect", { key: 1, x: 5, y: 5, width: 14, height: 14, rx: 2 })]);
export const RestartSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M3 12a9 9 0 1 0 3-6.7L3 8" }),
  c("path", { key: 2, d: "M3 3v5h5" }),
]);
export const SaveSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" }),
  c("polyline", { key: 2, points: "17 21 17 13 7 13 7 21" }),
  c("polyline", { key: 3, points: "7 3 7 8 15 8" }),
]);
export const DownloadSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }),
  c("polyline", { key: 2, points: "7 10 12 15 17 10" }),
  c("line", { key: 3, x1: 12, y1: 15, x2: 12, y2: 3 }),
]);
export const GitBranchSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 6, y1: 3, x2: 6, y2: 15 }),
  c("circle", { key: 2, cx: 18, cy: 6, r: 3 }),
  c("circle", { key: 3, cx: 6, cy: 18, r: 3 }),
  c("path", { key: 4, d: "M18 9a9 9 0 0 1-9 9" }),
]);
export const GitForkSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 18, r: 3 }),
  c("circle", { key: 2, cx: 6, cy: 6, r: 3 }),
  c("circle", { key: 3, cx: 18, cy: 6, r: 3 }),
  c("path", { key: 4, d: "M18 9v2a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V9" }),
  c("line", { key: 5, x1: 12, y1: 13, x2: 12, y2: 15 }),
]);
export const DiffSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 3v12" }),
  c("path", { key: 2, d: "M6 9h12" }),
  c("path", { key: 3, d: "M6 19h12" }),
]);
export const EyeSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z" }),
  c("circle", { key: 2, cx: 12, cy: 12, r: 3 }),
]);
export const HistorySvg = makeSvg((c) => [
  c("path", { key: 1, d: "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }),
  c("path", { key: 2, d: "M3 3v5h5" }),
  c("path", { key: 3, d: "M12 7v5l3 2" }),
]);
export const ShieldCheckSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" }),
  c("path", { key: 2, d: "m9 12 2 2 4-4" }),
]);
export const PackageZipSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M16.5 9.4 7.55 4.24" }),
  c("path", { key: 2, d: "M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z" }),
  c("polyline", { key: 3, points: "3.29 7 12 12 20.71 7" }),
  c("line", { key: 4, x1: 12, y1: 22, x2: 12, y2: 12 }),
]);
export const SlidesSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 2, y: 3, width: 20, height: 14, rx: 2 }),
  c("line", { key: 2, x1: 8, y1: 21, x2: 16, y2: 21 }),
  c("line", { key: 3, x1: 12, y1: 17, x2: 12, y2: 21 }),
  c("path", { key: 4, d: "m7 12 3-3 2 2 4-4" }),
]);
export const PatentStampSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 8, r: 5 }),
  c("polyline", { key: 2, points: "8.21 13.89 7 22 12 19 17 22 15.79 13.88" }),
]);
export const SparklesSvg = makeSvg((c) => [
  c("path", { key: 1, d: "m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z" }),
]);
export const CropBoxSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M6 2v14a2 2 0 0 0 2 2h14" }),
  c("path", { key: 2, d: "M18 22V8a2 2 0 0 0-2-2H2" }),
]);
export const ColumnsSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 2 }),
  c("line", { key: 2, x1: 12, y1: 3, x2: 12, y2: 21 }),
]);
export const BookSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M4 19.5A2.5 2.5 0 0 1 6.5 17H20" }),
  c("path", { key: 2, d: "M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" }),
]);
export const CodeSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "16 18 22 12 16 6" }),
  c("polyline", { key: 2, points: "8 6 2 12 8 18" }),
]);
export const TerminalSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "4 17 10 11 4 5" }),
  c("line", { key: 2, x1: 12, y1: 19, x2: 20, y2: 19 }),
]);
export const CubeSvg = makeSvg((c) => [
  c("path", { key: 1, d: "m21 16-9 5-9-5V8l9-5 9 5z" }),
  c("polyline", { key: 2, points: "3.3 8 12 13 20.7 8" }),
  c("line", { key: 3, x1: 12, y1: 21, x2: 12, y2: 13 }),
]);
export const AtomSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 2 }),
  c("ellipse", { key: 2, cx: 12, cy: 12, rx: 10, ry: 4.2, transform: "rotate(35 12 12)" }),
  c("ellipse", { key: 3, cx: 12, cy: 12, rx: 10, ry: 4.2, transform: "rotate(-35 12 12)" }),
]);
export const SendPromptSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "9 10 4 15 9 20" }),
  c("path", { key: 2, d: "M20 4v7a4 4 0 0 1-4 4H4" }),
]);
export const PlusSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 12, y1: 5, x2: 12, y2: 19 }),
  c("line", { key: 2, x1: 5, y1: 12, x2: 19, y2: 12 }),
]);
export const EditPenSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 20h9" }),
  c("path", { key: 2, d: "M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" }),
]);
export const FolderSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" }),
]);
export const CheckSvg = makeSvg((c) => [c("polyline", { key: 1, points: "20 6 9 17 4 12" })]);
export const UndoSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "9 14 4 9 9 4" }),
  c("path", { key: 2, d: "M20 20v-7a4 4 0 0 0-4-4H4" }),
]);
export const TargetSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 9 }),
  c("circle", { key: 2, cx: 12, cy: 12, r: 4 }),
  c("line", { key: 3, x1: 12, y1: 2, x2: 12, y2: 5 }),
]);
export const ExternalSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M15 3h6v6" }),
  c("path", { key: 2, d: "M10 14 21 3" }),
  c("path", { key: 3, d: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" }),
]);
export const ChartSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M3 3v18h18" }),
  c("path", { key: 2, d: "m7 15 4-5 4 3 5-7" }),
]);
export const SlidersSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 4, y1: 21, x2: 4, y2: 14 }),
  c("line", { key: 2, x1: 4, y1: 10, x2: 4, y2: 3 }),
  c("line", { key: 3, x1: 12, y1: 21, x2: 12, y2: 12 }),
  c("line", { key: 4, x1: 12, y1: 8, x2: 12, y2: 3 }),
  c("line", { key: 5, x1: 20, y1: 21, x2: 20, y2: 16 }),
  c("line", { key: 6, x1: 20, y1: 12, x2: 20, y2: 3 }),
  c("circle", { key: 7, cx: 4, cy: 12, r: 2 }),
  c("circle", { key: 8, cx: 12, cy: 10, r: 2 }),
  c("circle", { key: 9, cx: 20, cy: 14, r: 2 }),
]);
export const ChevronUpSvg = makeSvg((c) => [c("polyline", { key: 1, points: "18 15 12 9 6 15" })]);
export const RewindSvg = makeSvg((c) => [
  c("polygon", { key: 1, points: "11 19 2 12 11 5 11 19" }),
  c("polygon", { key: 2, points: "22 19 13 12 22 5 22 19" }),
]);
export const CommentPinSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" }),
  c("line", { key: 2, x1: 9, y1: 10, x2: 15, y2: 10 }),
]);
export const GaugeMeterSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M4.9 19.1A10 10 0 1 1 19.1 19.1" }),
  c("path", { key: 2, d: "m12 12 4-4" }),
  c("circle", { key: 3, cx: 12, cy: 12, r: 1.5 }),
]);
export const BrainMemorySvg = makeSvg((c) => [
  c("path", { key: 1, d: "M9.5 3A3.5 3.5 0 0 0 6 6.5c0 .6.15 1.16.42 1.65A3.5 3.5 0 0 0 5 11c0 1.3.7 2.43 1.75 3.04A3.5 3.5 0 0 0 9.5 20H11V3Z" }),
  c("path", { key: 2, d: "M14.5 3A3.5 3.5 0 0 1 18 6.5c0 .6-.15 1.16-.42 1.65A3.5 3.5 0 0 1 19 11c0 1.3-.7 2.43-1.75 3.04A3.5 3.5 0 0 1 14.5 20H13V3Z" }),
]);
export const SwimlaneSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 4, width: 18, height: 4, rx: 1 }),
  c("rect", { key: 2, x: 3, y: 10, width: 14, height: 4, rx: 1 }),
  c("rect", { key: 3, x: 3, y: 16, width: 18, height: 4, rx: 1 }),
]);
export const HunkCheckSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 3 }),
  c("polyline", { key: 2, points: "8 12.5 11 15.5 16.5 9.5" }),
]);
export const HunkRejectSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 3 }),
  c("line", { key: 2, x1: 9, y1: 9, x2: 15, y2: 15 }),
  c("line", { key: 3, x1: 15, y1: 9, x2: 9, y2: 15 }),
]);
export const OnionSkinSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 4, y: 4, width: 12, height: 12, rx: 2 }),
  c("rect", { key: 2, x: 8, y: 8, width: 12, height: 12, rx: 2 }),
]);
export const ContextRingSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 9, strokeOpacity: 0.3 }),
  c("path", { key: 2, d: "M12 3a9 9 0 0 1 8.5 6.1" }),
  c("circle", { key: 3, cx: 12, cy: 12, r: 3 }),
]);
export const PeerReviewSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 3 4 7v5c0 5 3.5 8.5 8 9 4.5-.5 8-4 8-9V7l-8-4z" }),
  c("path", { key: 2, d: "m9 12 2 2 4-4" }),
]);
export const SunSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 4 }),
  c("path", { key: 2, d: "M12 2v2.2M12 19.8V22M4.93 4.93l1.56 1.56M17.51 17.51l1.56 1.56M2 12h2.2M19.8 12H22M4.93 19.07l1.56-1.56M17.51 6.49l1.56-1.56" }),
]);
export const MoonSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 3a6.4 6.4 0 0 0 9 9 9 9 0 1 1-9-9Z" }),
]);
export const CompassGuideSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 9.2 }),
  c("polygon", { key: 2, points: "16.2 7.8 14 14 7.8 16.2 10 10 16.2 7.8" }),
]);
export const PanelLeftSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 2.5 }),
  c("line", { key: 2, x1: 9, y1: 3, x2: 9, y2: 21 }),
]);
export const PanelRightSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 2.5 }),
  c("line", { key: 2, x1: 15, y1: 3, x2: 15, y2: 21 }),
]);
export const AttachPaperclipSvg = makeSvg((c) => [
  c("path", { key: 1, d: "m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" }),
]);
export const SlashCommandSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 3, width: 18, height: 18, rx: 5 }),
  c("line", { key: 2, x1: 14.5, y1: 7.5, x2: 9.5, y2: 16.5 }),
]);
export const ArrowUpSendSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 12, y1: 19, x2: 12, y2: 5 }),
  c("polyline", { key: 2, points: "6.5 10.5 12 5 17.5 10.5" }),
]);
export const LockVaultSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 4, y: 11, width: 16, height: 10, rx: 2.5 }),
  c("path", { key: 2, d: "M8 11V7a4 4 0 0 1 8 0v4" }),
  c("circle", { key: 3, cx: 12, cy: 16, r: 1 }),
]);
export const UnlockVaultSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 4, y: 11, width: 16, height: 10, rx: 2.5 }),
  c("path", { key: 2, d: "M8 11V7a4 4 0 0 1 7.6-1.5" }),
]);
export const FlaskMveSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M10 2v6.2L4.7 17.4a2 2 0 0 0 1.7 3h11.2a2 2 0 0 0 1.7-3L14 8.2V2" }),
  c("line", { key: 2, x1: 8.5, y1: 2, x2: 15.5, y2: 2 }),
  c("path", { key: 3, d: "M7.2 15h9.6" }),
]);
export const CitationSealSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M5 3h9.5L19 7.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" }),
  c("polyline", { key: 2, points: "14 3 14 8 19 8" }),
  c("path", { key: 3, d: "m8.5 14.2 2.1 2.1 4.6-4.6" }),
]);
export const RelayWindowSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3, y: 5, width: 11, height: 11, rx: 2 }),
  c("path", { key: 2, d: "M10 19h8a3 3 0 0 0 3-3V8" }),
  c("polyline", { key: 3, points: "16 5 19 8 16 11" }),
]);
export const CheckCircleSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 9 }),
  c("path", { key: 2, d: "m8.5 12.2 2.3 2.3 4.8-4.8" }),
]);
export const AlertTriangleSvg = makeSvg((c) => [
  c("path", { key: 1, d: "m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" }),
  c("line", { key: 2, x1: 12, y1: 9, x2: 12, y2: 13 }),
  c("line", { key: 3, x1: 12, y1: 17, x2: 12.01, y2: 17 }),
]);
export const CloseXSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 18, y1: 6, x2: 6, y2: 18 }),
  c("line", { key: 2, x1: 6, y1: 6, x2: 18, y2: 18 }),
]);
export const ChevronRightSvg = makeSvg((c) => [c("polyline", { key: 1, points: "9 18 15 12 9 6" })]);
export const ChevronLeftSvg = makeSvg((c) => [c("polyline", { key: 1, points: "15 18 9 12 15 6" })]);
export const DatabaseSvg = makeSvg((c) => [
  c("ellipse", { key: 1, cx: 12, cy: 5, rx: 8, ry: 3 }),
  c("path", { key: 2, d: "M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5" }),
  c("path", { key: 3, d: "M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" }),
]);
export const SearchLensSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 11, cy: 11, r: 7 }),
  c("line", { key: 2, x1: 20, y1: 20, x2: 16.2, y2: 16.2 }),
]);
export const LayersSvg = makeSvg((c) => [
  c("polygon", { key: 1, points: "12 2 2 7 12 12 22 7 12 2" }),
  c("polyline", { key: 2, points: "2 12 12 17 22 12" }),
  c("polyline", { key: 3, points: "2 17 12 22 22 17" }),
]);
export const PinSvg = makeSvg((c) => [
  c("line", { key: 1, x1: 12, y1: 17, x2: 12, y2: 22 }),
  c("path", { key: 2, d: "M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z" }),
]);
export const ArchiveBoxSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 2, y: 4, width: 20, height: 5, rx: 1.5 }),
  c("path", { key: 2, d: "M4 9v9a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9" }),
  c("line", { key: 3, x1: 10, y1: 13, x2: 14, y2: 13 }),
]);
export const TrashSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "3 6 5 6 21 6" }),
  c("path", { key: 2, d: "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" }),
  c("line", { key: 3, x1: 10, y1: 11, x2: 10, y2: 17 }),
  c("line", { key: 4, x1: 14, y1: 11, x2: 14, y2: 17 }),
]);
export const CopyCloneSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 9, y: 9, width: 13, height: 13, rx: 2.5 }),
  c("path", { key: 2, d: "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" }),
]);
export const RefreshSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }),
  c("path", { key: 2, d: "M3 3v5h5" }),
  c("path", { key: 3, d: "M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16" }),
  c("path", { key: 4, d: "M16 16h5v5" }),
]);
export const ServerNodeSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 2, y: 3, width: 20, height: 7, rx: 2 }),
  c("rect", { key: 2, x: 2, y: 14, width: 20, height: 7, rx: 2 }),
  c("line", { key: 3, x1: 6, y1: 6.5, x2: 6.01, y2: 6.5 }),
  c("line", { key: 4, x1: 6, y1: 17.5, x2: 6.01, y2: 17.5 }),
]);
export const PlugMcpSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M12 22v-5" }),
  c("path", { key: 2, d: "M9 8V2" }),
  c("path", { key: 3, d: "M15 8V2" }),
  c("path", { key: 4, d: "M18 8v5a6 6 0 0 1-12 0V8Z" }),
]);
export const ChevronDownSvg = makeSvg((c) => [c("polyline", { key: 1, points: "6 9 12 15 18 9" })]);
export const MoreHorizontalSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 5, cy: 12, r: 1.25 }),
  c("circle", { key: 2, cx: 12, cy: 12, r: 1.25 }),
  c("circle", { key: 3, cx: 19, cy: 12, r: 1.25 }),
]);
export const BoltFastSvg = makeSvg((c) => [
  c("polygon", { key: 1, points: "13 2 3 14 12 14 11 22 21 10 12 10 13 2" }),
]);
export const GlobeSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 9.5 }),
  c("line", { key: 2, x1: 2.5, y1: 12, x2: 21.5, y2: 12 }),
  c("path", { key: 3, d: "M12 2.5a14.5 14.5 0 0 1 0 19 14.5 14.5 0 0 1 0-19" }),
]);
export const ActivityPulseSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "22 12 18 12 15 20 9 4 6 12 2 12" }),
]);
export const SquarePlusSvg = makeSvg((c) => [
  c("rect", { key: 1, x: 3.5, y: 3.5, width: 17, height: 17, rx: 4 }),
  c("line", { key: 2, x1: 12, y1: 8, x2: 12, y2: 16 }),
  c("line", { key: 3, x1: 8, y1: 12, x2: 16, y2: 12 }),
]);
export const FolderPlusSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" }),
  c("line", { key: 2, x1: 12, y1: 10.5, x2: 12, y2: 16.5 }),
  c("line", { key: 3, x1: 9, y1: 13.5, x2: 15, y2: 13.5 }),
]);
export const ChevronsUpDownSvg = makeSvg((c) => [
  c("polyline", { key: 1, points: "7 15 12 20 17 15" }),
  c("polyline", { key: 2, points: "7 9 12 4 17 9" }),
]);
export const StatusIdleCircleSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 8.5, strokeOpacity: 0.65 }),
]);
export const StatusRunningRingSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 8.5, strokeDasharray: "3.4 3.2" }),
]);
export const StatusDoneCircleSvg = makeSvg((c) => [
  c("circle", { key: 1, cx: 12, cy: 12, r: 8.5, strokeOpacity: 0.72 }),
  c("polyline", { key: 2, points: "8.4 12.3 10.9 14.8 15.8 9.6" }),
]);
export const CloudHostMiniSvg = makeSvg((c) => [
  c("path", { key: 1, d: "M17.5 19H7a4.5 4.5 0 0 1-.8-8.93A6 6 0 0 1 17.8 9a3.8 3.8 0 0 1-.3 10Z" }),
]);
export const AgentKnotSvg = makeSvg((c) => [
  c("ellipse", { key: 1, cx: 12, cy: 12, rx: 9.2, ry: 4.4, transform: "rotate(45 12 12)" }),
  c("ellipse", { key: 2, cx: 12, cy: 12, rx: 9.2, ry: 4.4, transform: "rotate(-45 12 12)" }),
  c("circle", { key: 3, cx: 12, cy: 12, r: 1.8 }),
]);

export function SciAutoBrandSvg({ className = "size-5 shrink-0" }) {
  return h(
    "svg",
    {
      xmlns: "http://www.w3.org/2000/svg",
      viewBox: "0 0 64 64",
      fill: "none",
      "aria-hidden": "true",
      "data-sciauto-brand-icon": "true",
      className,
    },
    h("rect", { x: 4, y: 4, width: 56, height: 56, rx: 14, fill: "currentColor", fillOpacity: 0.08, stroke: "currentColor", strokeOpacity: 0.24, strokeWidth: 2 }),
    h("ellipse", {
      cx: 32,
      cy: 32,
      rx: 20,
      ry: 9,
      transform: "rotate(-45 32 32)",
      stroke: "currentColor",
      strokeWidth: 2.6,
    }),
    h("ellipse", {
      cx: 32,
      cy: 32,
      rx: 20,
      ry: 9,
      transform: "rotate(45 32 32)",
      stroke: "currentColor",
      strokeOpacity: 0.72,
      strokeWidth: 2.6,
    }),
    h("circle", { cx: 32, cy: 32, r: 4, fill: "currentColor" }),
  );
}

export function attachmentKind(nameOrPath) {
  const s = String(nameOrPath || "").trim().toLowerCase();
  if (/\.(mrc|map|rec|nii|nii\.gz|dcm|dicom|ply|stl|obj|vtk)$/.test(s)) return "volume";
  if (/\.(pdb|ent|sdf|mol|xyz|fasta|fa|aln|nwk|tre)$/.test(s)) return "molecule";
  if (/\.(ipynb|py|r|csv|tsv|sav|xlsx|npy|npz|h5|hdf5|mat)$/.test(s)) return "data";
  if (/\.(svg|png|jpg|jpeg|webp|drawio)$/.test(s)) return "figure";
  return "file";
}

export function AttachmentFormatIcon({ name, className = "size-3.5 shrink-0" }) {
  const kind = attachmentKind(name);
  if (kind === "volume") return h(CubeSvg, { className });
  if (kind === "molecule") return h(AtomSvg, { className });
  if (kind === "data") return h(TerminalSvg, { className });
  if (kind === "figure") return h(ChartSvg, { className });
  return h(BookSvg, { className });
}

export function IconAction({
  icon: IconComp,
  label = "",
  ariaLabel = "",
  title = "",
  iconOnly = false,
  variant = "outline",
  size = "sm",
  className = "",
  disabled = false,
  onClick,
  type = "button",
  ...rest
}) {
  const fullTip = title || ariaLabel || label;
  const fullAria = ariaLabel || title || label;
  const pure = iconOnly || !label;
  return h(
    Button,
    {
      type,
      variant,
      size: pure ? "icon-sm" : size,
      disabled,
      onClick,
      "aria-label": fullAria || undefined,
      title: fullTip || undefined,
      className: pure
        ? `sciauto-icon-btn size-7 shrink-0 rounded-full p-0 ${className}`.trim()
        : `sciauto-compact-btn h-7 shrink-0 gap-1.5 rounded-full px-2.5 text-xs font-medium ${className}`.trim(),
      ...rest,
    },
    IconComp ? h(IconComp, { className: "size-3.5 shrink-0" }) : null,
    !pure ? h("span", { className: "truncate" }, label) : null,
  );
}
