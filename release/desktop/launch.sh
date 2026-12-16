#!/bin/sh
set -eu
# Cloud-independent local launcher for SCIAuto (Linux & macOS).
# Supports both local-python (.venv) and local-docker (self-built local/sciauto-* images).

root=${SCIAUTO_APP_ROOT:-$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)}
state=${XDG_STATE_HOME:-"$HOME/.local/state"}/sciauto-desktop
if [ "$(uname -s)" = Darwin ]; then state="$HOME/Library/Application Support/SCIAuto"; fi
state=${SCIAUTO_DESKTOP_STATE:-"$state"}
umask 077
mkdir -p "$state"
log="$state/startup.log"
profile="$state/setup-profile.json"

if [ "$(uname -s)" = Darwin ]; then
  PATH="$PATH:/opt/homebrew/bin:/Library/TeX/texbin:/Library/Frameworks/R.framework/Resources/bin:/Applications/Docker.app/Contents/Resources/bin:$HOME/Applications/Docker.app/Contents/Resources/bin:/usr/local/bin"
else
  PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
fi
if [ -x "$root/python/bin/python3" ]; then
  unset PYTHONHOME PYTHONPATH
  SCIAUTO_PYTHON="$root/python/bin/python3"
  PYTHONDONTWRITEBYTECODE=1
  export SCIAUTO_PYTHON PYTHONDONTWRITEBYTECODE
fi
export PATH

action=""
quiet=0
open_browser=0
cfg_mode=""
cfg_roles=""
cfg_mirror=""
source_build=0
include_hindsight=0
download_memory=0
cfg_port="${SCIAUTO_WEB_PORT:-}"
cfg_library=""
cfg_python=""
defer_build=0

for arg in "$@"; do
  case "$arg" in
    --check) action="check" ;;
    --native-url) action="native"; quiet=1 ;;
    --stop) action="stop" ;;
    --configure|--setup) action="configure" ;;
    --quiet) quiet=1 ;;
    --open-browser) open_browser=1 ;;
    --defer-build) defer_build=1 ;;
    --build-from-source) source_build=1; action="configure" ;;
    --include-memory|--include-hindsight) include_hindsight=1 ;;
    --download-memory) download_memory=1 ;;
    --mode=*) cfg_mode="${arg#--mode=}"; [ -n "$action" ] || action="configure" ;;
    --roles=*) cfg_roles="${arg#--roles=}" ;;
    --mirror=*) cfg_mirror="${arg#--mirror=}" ;;
    --port=*) cfg_port="${arg#--port=}" ;;
    --library=*) cfg_library="${arg#--library=}" ;;
    --python=*) cfg_python="${arg#--python=}" ;;
    *) printf '支持的参数: --configure [--mode=local-python|local-docker] [--roles=...] [--mirror=official|tuna|ustc] [--port=...] [--library=...] [--defer-build | --build-from-source [--include-memory]] | --download-memory | --check | --stop | --open-browser\n' >&2; exit 1 ;;
  esac
done

failure_code=1
fail() {
  printf '%s\n' "$*" >&2
  printf '%s\n' "$*" >> "$log"
  [ "$action" != "check" ] && [ "$quiet" -eq 0 ] || exit "$failure_code"
  case "$(uname -s)" in
    Darwin) /usr/bin/osascript - "$*" <<'APPLESCRIPT' || :
on run argv
 display alert "SCIAuto" message (item 1 of argv)
end run
APPLESCRIPT
    ;;
    *) if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
         if command -v zenity >/dev/null 2>&1; then zenity --error --title=SCIAuto --text="$*" || :
         else xdg-open "$log" >/dev/null 2>&1 || :; fi
       fi ;;
  esac
  exit "$failure_code"
}

find_python311() {
  if [ -n "$cfg_python" ] && [ -x "$cfg_python" ]; then printf '%s\n' "$cfg_python"; return 0; fi
  if [ -x "$root/python/bin/python3" ]; then printf '%s\n' "$root/python/bin/python3"; return 0; fi
  for cand in "${SCIAUTO_PYTHON:-}" python3 python3.13 python3.12 python3.11; do
    [ -n "$cand" ] || continue
    bin=$(command -v "$cand" 2>/dev/null || :)
    [ -n "$bin" ] || continue
    if "$bin" -Ic 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' >/dev/null 2>&1; then
      printf '%s\n' "$bin"
      return 0
    fi
  done
  return 1
}

stop_host_pair() {
  [ -f "$state/host-pair-daemon.json" ] || return 0
  pair_python=$(find_python311) || return 1
  "$pair_python" -B "$root/local_setup.py" stop-host-pair --state "$state" >> "$log" 2>&1
}

guard_new_pair() {
  # Leave a pre-existing bridge alone if launching a second window fails.
  if [ ! -f "$state/host-pair-daemon.json" ]; then
    trap 'rc=$?; if [ "$rc" -ne 0 ]; then stop_host_pair || printf "%s\n" "本机配对服务未停止。" >> "$log"; fi; exit "$rc"' EXIT
  fi
}

resolve_docker_endpoint() {
  # EX_UNAVAILABLE is distinct from a failed compose down. The Mac app
  # can offer local mode only when it could not reach the engine.
  if [ "$action" = "stop" ]; then failure_code=69; fi
  command -v docker >/dev/null 2>&1 || fail '未检测到本机 Docker，请先启动 Docker 或运行 sciauto --configure --mode=local-python 切换至本机 Python 模式。'
  docker_bin=$(command -v docker)
  if [ -n "${DOCKER_CONTEXT:-}" ]; then
    endpoint=$("$docker_bin" context inspect --format '{{.Endpoints.docker.Host}}' -- "$DOCKER_CONTEXT") || fail '无法读取 Docker 上下文。'
  elif [ -n "${DOCKER_HOST:-}" ]; then
    endpoint=$DOCKER_HOST
  else
    endpoint=$("$docker_bin" context inspect --format '{{.Endpoints.docker.Host}}') || fail '无法读取 Docker 上下文。'
  fi
  case "$endpoint" in unix:///*) ;; *) fail 'SCIAuto 需要本机 Docker 引擎 (Unix Socket)。' ;; esac
  unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH
  engine=$("$docker_bin" --host "$endpoint" info --format '{{.OSType}}/{{.Architecture}}' 2>/dev/null) || fail '无法连接本机 Docker 引擎，请确认引擎已启动。'
  failure_code=1
  case "$engine" in linux/x86_64|linux/amd64) arch=amd64 ;; linux/aarch64|linux/arm64) arch=arm64 ;; *) fail "不支持的 Docker 平台 $engine" ;; esac
  [ "$(cat "$root/architecture")" = "$arch" ] || fail '安装包与本机 Docker 引擎架构不一致。'
  "$docker_bin" --host "$endpoint" compose version >/dev/null 2>&1 || fail '请启用 Docker Compose v2。'
}

role_checked() {
  case ",$prior_roles," in *",$1,"*) printf TRUE ;; *) printf FALSE ;; esac
}

interactive_wizard() {
  if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && command -v zenity >/dev/null 2>&1; then
    choice=$(zenity --list --radiolist --title="SCIAuto 本地环境与部署配置" \
      --text="选择 SCIAuto 本机部署方式（所有组件均在本机自行配置，零云端镜像库依赖）：" \
      --column="选择" --column="模式" --column="说明" \
      TRUE "local-python" "本机原生 Python 虚拟环境（免 Docker · 离线秒级安装）" \
      FALSE "local-docker" "本地 Docker 容器隔离自构建（按需勾选角色）" --width=680 --height=280 || :)
    [ -n "$choice" ] || exit 1
    cfg_mode="$choice"
    if [ "$cfg_mode" = "local-docker" ]; then
      prior_roles=$("$py_bin" -B "$root/local_setup.py" launch-profile --state "$state" --docker-roles) ||
        fail '无法读取已有组件选择，请检查设置。'
      roles_sel=$(zenity --list --checklist --title="选择要在本机构建的 Docker 隔离角色" \
        --text="工作台始终启用。首次构建缺少的镜像需要联网。" \
        --column="启用" --column="角色" --column="说明" \
        "$(role_checked paper)" "paper" "文献检索与引文审计" \
        "$(role_checked science)" "science" "断网科学计算沙箱 (NumPy/SciPy/R)" \
        "$(role_checked typesetter)" "typesetter" "学术排版沙箱 (XeLaTeX/LuaLaTeX/Tectonic)" --separator="," --width=680 --height=300) || exit 1
      cfg_roles="workbench${roles_sel:+,$roles_sel}"
      mir_sel=$(zenity --list --radiolist --title="选择本地构建软件源" \
        --column="选择" --column="源" --column="说明" \
        TRUE "official" "官方默认源 (deb.debian.org / pypi.org)" \
        FALSE "tuna" "清华大学 TUNA 开源镜像站" \
        FALSE "ustc" "中国科大 USTC 开源镜像站" --width=560 --height=260) || exit 1
      [ -z "$mir_sel" ] || cfg_mirror="$mir_sel"
    fi
  elif [ -t 0 ]; then
    printf '\n=== SCIAuto 本地环境与部署配置向导（零云端镜像依赖）===\n'
    printf '  1) local-python : 本机原生 Python 3.11+ 虚拟环境模式（免 Docker，离线秒级配置）\n'
    printf '  2) local-docker : 本地 Docker 容器隔离自构建模式（按需选择角色在本机构建）\n'
    printf '请选择模式 [1/2，默认 1]: '
    read -r ans || ans="1"
    case "${ans:-1}" in
      2|local-docker)
        cfg_mode="local-docker"
        printf '首次构建缺失的镜像需要联网。选择角色（逗号分隔，workbench 必选）[回车保留原选择，新装默认 workbench,paper,science,typesetter]：'
        read -r r_ans || r_ans=""
        [ -z "$r_ans" ] || cfg_roles="$r_ans"
        printf '请选择本地构建基础源 [official/tuna/ustc，默认 official]: '
        read -r m_ans || m_ans=""
        [ -z "$m_ans" ] || cfg_mirror="$m_ans"
        ;;
      *) cfg_mode="local-python" ;;
    esac
  else
    if find_python311 >/dev/null 2>&1; then cfg_mode="local-python"; else cfg_mode="local-docker"; fi
  fi
}

run_configure() {
  py_bin=$(find_python311) || fail '配置向导需要本机安装 Python >= 3.11。'
  if [ "$source_build" -eq 1 ]; then cfg_mode="${cfg_mode:-local-docker}"; fi
  if [ -z "$cfg_mode" ]; then
    if [ "$quiet" -eq 1 ]; then cfg_mode="local-python"; else interactive_wizard; fi
  fi
  set -- -B "$root/local_setup.py" configure --runtime "$root" --state "$state" --mode "$cfg_mode"
  if [ "$source_build" -eq 1 ]; then set -- "$@" --build-from-source; fi
  if [ "$include_hindsight" -eq 1 ]; then set -- "$@" --include-memory; fi
  [ -z "$cfg_mirror" ] || set -- "$@" --mirror "$cfg_mirror"
  if [ "$source_build" -ne 1 ] || [ ! -f "$profile" ] || [ -n "$cfg_port" ]; then
    set -- "$@" --port "${cfg_port:-$((56543 + $(id -u) % 1000))}"
  fi
  [ -z "$cfg_roles" ] || set -- "$@" --roles "$cfg_roles"
  [ -z "$cfg_library" ] || set -- "$@" --projects-dir "$cfg_library"
  if [ "$cfg_mode" = "local-python" ]; then set -- "$@" --python "$py_bin"; fi
  [ "$defer_build" -eq 0 ] || set -- "$@" --defer-build
  if [ "$cfg_mode" = "local-docker" ] && [ "$defer_build" -eq 0 ]; then
    resolve_docker_endpoint
    guard_new_pair
    set -- "$@" --docker-bin "$docker_bin" --docker-host "$endpoint"
  fi
  "$py_bin" "$@" >> "$log" 2>&1 || fail "本地环境配置失败，详见 $log"
}

if [ "$download_memory" -eq 1 ]; then
  for option in "$@"; do
    case "$option" in
      --download-memory|--quiet|--configure|--setup|--mode=local-docker|--python=*) ;;
      *) fail '请单独使用 --download-memory，不能同时构建或修改工作台设置。' ;;
    esac
  done
  py_bin=$(find_python311) || fail '下载 SCIAutoMemory 需要 Python 3.11 或更高版本。'
  resolve_docker_endpoint
  exec "$py_bin" -IB "$root/local_setup.py" fetch-memory --runtime "$root" --docker-bin "$docker_bin" --docker-host "$endpoint"
fi

if [ "$include_hindsight" -eq 1 ] && [ "$source_build" -ne 1 ]; then
  fail '请在从零构建时使用 --include-memory。'
fi

if [ "$action" = "configure" ]; then
  run_configure
  exit 0
fi

# Existing Docker installations can start without a Python interpreter. In that
# case accept only the explicit mode and port format written by local_setup.
generated_profile() {
  awk '
    NR == 1 && /^\{"mode":"local-(docker|python)"\}$/ { compact=1; mode=$0; sub(/^.*:"/,"",mode); sub(/"\}$/,"",mode) }
    NR == 1 && /^\{$/ { multiline=1 }
    /^  "mode": "local-(docker|python)",?$/ { modes++; mode=$2; gsub(/[",]/,"",mode) }
    /^  "port": / { ports++; port=$2; sub(/,$/,"",port) }
    END {
      if (!(compact && NR == 1) && !(multiline && $0 == "}" && modes == 1 && ports <= 1)) exit 1
      print mode ":" (port == "" ? "56543" : port)
    }
  ' "$profile"
}

read_profile() {
  if [ -n "$py_bin" ] && [ -f "$root/local_setup.py" ]; then
    saved=$("$py_bin" -B "$root/local_setup.py" launch-profile --state "$state" 2>>"$log") ||
      fail '本地运行配置无效，请重新运行 sciauto --configure。'
  else
    saved=$(generated_profile) || fail '无法识别本地配置，请先恢复 Python 运行环境。'
  fi
  mode=${saved%%:*}
  case "$mode" in
    local-python) [ -n "$py_bin" ] || fail '未找到本机 Python >= 3.11 解释器。' ;;
    local-docker) ;;
    *) fail '无法识别本地运行模式。' ;;
  esac
  [ "$action" != "stop" ] || return 0
  port=${cfg_port:-${saved#*:}}
  case "$port" in ''|0*|*[!0-9]*) fail '工作台端口无效。' ;; esac
  [ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || fail '工作台端口超出范围。'
  # A saved default is not an override. start-python reads it again under
  # the service lock, which can be acquired after another configuration.
  if [ -n "$cfg_port" ]; then export SCIAUTO_WEB_PORT="$cfg_port"; fi
}

py_bin=$(find_python311 || :)
project="sciauto-desktop-$(id -u)"

if [ "$action" = "stop" ]; then
  mode=""
  if [ -f "$profile" ]; then read_profile; fi
  stop_host_pair || fail "未能停止本机配对服务，详见 $log"
  if [ "$mode" = "local-python" ]; then
    "$py_bin" -B "$root/local_setup.py" stop-python --state "$state" >> "$log" 2>&1 || fail "未能停止本机工作台，详见 $log"
    exit 0
  fi
  if [ -f "$state/compose.active.json" ]; then
    resolve_docker_endpoint
    "$docker_bin" --host "$endpoint" compose --env-file /dev/null -f "$state/compose.active.json" -p "$project" down >> "$log" 2>&1 || fail "停止容器失败，详见 $log"
  fi
  exit 0
fi

if [ ! -f "$profile" ]; then
  [ "$action" != "check" ] || fail '尚未完成本地环境配置，请先运行 sciauto --configure。'
  run_configure
fi

open_desktop_window() {
  target_url="$1"
  if [ "$action" = "native" ]; then
    # Only the app's private pipe may receive the bootstrap fragment.
    [ -p /dev/stdout ] || fail '请从 SCIAuto 应用打开工作台。'
    printf '%s\n' "$target_url"
    return 0
  fi
  if [ "$open_browser" -eq 0 ]; then
    if [ "$(uname -s)" = Darwin ]; then
      for mac_bin in \
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
        "/Applications/Chromium.app/Contents/MacOS/Chromium"; do
        if [ -x "$mac_bin" ]; then
          "$mac_bin" --app="$target_url" --user-data-dir="$state/app-window" >/dev/null 2>&1 &
          return 0
        fi
      done
    elif [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
      for app_bin in chromium chromium-browser microsoft-edge microsoft-edge-stable google-chrome google-chrome-stable brave-browser; do
        if command -v "$app_bin" >/dev/null 2>&1; then
          "$app_bin" --app="$target_url" --user-data-dir="$state/app-window" --class=SCIAuto >/dev/null 2>&1 &
          return 0
        fi
      done
    fi
  fi
  if [ "$(uname -s)" = Darwin ]; then open "$target_url"; else xdg-open "$target_url"; fi
}

read_profile
if [ "$mode" = "local-python" ]; then
  url=$("$py_bin" -B "$root/local_setup.py" start-python --runtime "$root" --state "$state" 2>>"$log") || fail "本机工作台启动失败，详见 $log"
  [ "$action" != "check" ] || exit 0
  open_desktop_window "$url"
  exit 0
fi

# local-docker launch path (builds/upgrades locally on commit or wheel drift, zero ghcr.io pulls)
if [ "$action" = "check" ] && [ -z "$py_bin" ] && [ -f "$root/installation_check.py" ]; then
  fail '无法完成安装验收。请先恢复宿主 Python，再执行 --check。'
fi
resolve_docker_endpoint
dock() { "$docker_bin" --host "$endpoint" "$@"; }
ui_override=""
if [ -z "$py_bin" ]; then
  if [ ! -f "$state/compose.active.json" ] || grep -q '"imagesBuilt": false' "$profile" 2>/dev/null; then
    fail '首次生成本地容器镜像需要 Python >= 3.11 执行配置脚本。'
  elif grep -Eq 'SCIAUTO_DIST_DIR|/opt/sciauto-dist' "$state/compose.active.json"; then
    # Without Python we cannot regenerate Compose. Ignore a legacy mount for this
    # launch without rewriting the user's saved configuration or touching volumes.
    if [ -z "${SCIAUTO_DIST_DIR:-}" ] ||
       printf '%s\n' "${SCIAUTO_UI_MODE:-}" | grep -iq '^[[:space:]]*open[[:space:]]*$'; then
      ui_override='{"services":{"sciauto-web":{"environment":{"SCIAUTO_UI_MODE":"open","SCIAUTO_DIST_DIR":""}}}}'
    fi
  fi
fi

unset SCIAUTO_PROJECTS_VOLUME SCIAUTO_VAULT_VOLUME SCIAUTO_CREDENTIALS_VOLUME SCIAUTO_IPC_VOLUME COMPOSE_PROFILES
binding="$state/restored.env"
if [ -f "$binding" ]; then
  group=''; count=0; matched=0; seen=' '
  while IFS='=' read -r key value || [ -n "$key" ]; do
    case "$key" in
      COMPOSE_PROJECT_NAME) [ "$value" = "$project" ] || fail '恢复记录与本用户实例不匹配。'; matched=1; continue;;
      SCIAUTO_PROJECTS_VOLUME) role=projects;; SCIAUTO_VAULT_VOLUME) role=vault;;
      SCIAUTO_CREDENTIALS_VOLUME) role=credentials;; SCIAUTO_IPC_VOLUME) role=ipc;;
      *) fail '恢复记录字段无效。';;
    esac
    case "$seen" in *" $role "*) fail '恢复卷角色重复。';; esac
    seen="$seen$role "; token=${value#"${project}_restore_"}; token=${token%"_${role}"}
    case "$token" in *[!a-f0-9]*) fail '恢复卷名称无效。';; esac
    [ "${#token}" -eq 32 ] && [ "$value" = "${project}_restore_${token}_${role}" ] && [ "${group:-$token}" = "$token" ] || fail '恢复卷必须属于同一组。'
    group=$token
    label=$(dock volume inspect --format '{{index .Labels "com.docker.compose.project"}}/{{index .Labels "com.docker.compose.volume"}}' "$value") || fail '找不到恢复卷。'
    [ "$label" = "$project/sciauto_$role" ] || fail '恢复卷角色或实例不匹配。'
    export "$key=$value"; count=$((count+1))
  done < "$binding"
  [ "$count" -eq 4 ] && [ "$matched" -eq 1 ] || fail '恢复记录不完整。'
fi

compose() {
  if [ -n "$ui_override" ]; then
    printf '%s\n' "$ui_override" | dock compose --env-file /dev/null -f "$state/compose.active.json" -f - -p "$project" "$@"
  else
    dock compose --env-file /dev/null -f "$state/compose.active.json" -p "$project" "$@"
  fi
}
if [ -n "$py_bin" ]; then
  guard_new_pair
  # The launcher holds the profile lock through image preparation, up and acknowledgement.
  set --
  if [ "$action" = "check" ]; then set -- --verify-installation; fi
  port=$("$py_bin" -B "$root/local_setup.py" ensure-docker --runtime "$root" --state "$state" "$@" \
    --docker-bin "$docker_bin" --docker-host "$endpoint" --apply-project "$project" 2>>"$log") ||
    fail "本地容器镜像准备或启动失败，详见 $log"
  case "$port" in ''|0*|*[!0-9]*) fail '启动端口回执无效。' ;; esac
else
  export SCIAUTO_WEB_PORT="$port"
  compose up -d --no-build --pull never >> "$log" 2>&1 || fail "工作台容器启动失败，详见 $log"
fi
export SCIAUTO_WEB_PORT="$port"

trap - EXIT
n=0
url=''
while [ "$n" -lt 90 ]; do
  cand=$(compose exec -T sciauto-web cat /home/sciauto/.sciauto-runtime/browser-url 2>/dev/null || :)
  case "$cand" in "http://127.0.0.1:$port/"*"#"*) url="$cand"; break ;; esac
  n=$((n+1)); sleep 1
done
[ -n "$url" ] || fail "工作台未在预期端口 $port 就绪，详见 $log"
[ "$action" != "check" ] || exit 0
open_desktop_window "$url"
