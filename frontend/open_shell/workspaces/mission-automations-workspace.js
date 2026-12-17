// Clean-room MIT Mission Control, Attention Inbox & Scheduled Automations Workspace for Open Shell.
import { n as react } from "./sciauto-jsx-runtime.js";
import { MissionAndAutomationsHub } from "../../ui/mission-and-automations.js";
import { HealthDiagnostics } from "../components/health-diagnostics.js";

const React = react(),
  h = React.createElement;

export function MissionAutomationsWorkspace({
  project,
  projects = [],
  initialSection = "all",
  request,
  onOpenSession,
  onOpenWorkflow,
  onSummaryChange,
}) {
  return h(MissionAndAutomationsHub, {
    project,
    projects,
    initialSection,
    request,
    onOpenSession,
    onOpenWorkflow,
    onSummaryChange,
    HealthDiagnostics,
  });
}
