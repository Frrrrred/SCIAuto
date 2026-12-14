import Cocoa
import WebKit

private let smoke = CommandLine.arguments.contains("--mac-smoke")
// Only the second, explicitly requested test in a fresh hosted runner HOME
// may confirm the private Typst wheel. System installers always require a user.
private let verifyTypst: Bool = {
    let env = ProcessInfo.processInfo.environment
    guard smoke, env["SCIAUTO_VERIFY_TYPST"] == "1", env["GITHUB_ACTIONS"] == "true",
          env["SCIAUTO_RUNNER"] == "github-hosted", let tmp = env["RUNNER_TEMP"],
          let home = env["HOME"], home.hasSuffix("/tool-ui") else { return false }
    let base = URL(fileURLWithPath: tmp).resolvingSymlinksInPath().path
    return base != "/" && URL(fileURLWithPath: home).resolvingSymlinksInPath().path.hasPrefix(base + "/")
}()
private let stateDirectory: URL = {
    if let override = ProcessInfo.processInfo.environment["SCIAUTO_DESKTOP_STATE"], !override.isEmpty {
        return URL(fileURLWithPath: override, isDirectory: true)
    }
    return FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/SCIAuto", isDirectory: true)
}()

private func finishTest(_ error: String? = nil) -> Never {
    if let reason = error {
        FileHandle.standardError.write(Data("SCIAuto macOS test failed: \(reason)\n".utf8))
        exit(EXIT_FAILURE)
    }
    print("SCIAUTO_MAC_UI_OK")
    fflush(stdout)
    exit(EXIT_SUCCESS)
}

// The installation probe creates its own temporary HOME. Refuse to capture a
// previous session or start a smoke run against a normal user's library.
private func isolatedSmokeState() -> Bool {
    let env = ProcessInfo.processInfo.environment
    guard let home = env["HOME"], let temp = env["TMPDIR"], let state = env["SCIAUTO_DESKTOP_STATE"],
          state.hasPrefix("/"), home.hasPrefix("/"), temp.hasPrefix("/") else { return false }
    let root = URL(fileURLWithPath: home).resolvingSymlinksInPath().standardizedFileURL.path
    let temporary = URL(fileURLWithPath: temp).resolvingSymlinksInPath().standardizedFileURL.path
    let directory = stateDirectory.resolvingSymlinksInPath().standardizedFileURL.path
    guard root == temporary, root != "/", directory.hasPrefix(root + "/") else { return false }
    let files = FileManager.default
    if !files.fileExists(atPath: directory) { return true }
    return (try? files.contentsOfDirectory(atPath: directory))?.isEmpty == true
}

// The launcher's stdout carries a private bootstrap URL. Never log it or pass it as a shell argument.
private func runLauncher(_ arguments: [String], onExit: (Int32) -> Void = { _ in }) -> String? {
    guard let resources = Bundle.main.resourceURL else { return nil }
    let task = Process()
    let output = Pipe()
    task.executableURL = URL(fileURLWithPath: "/bin/sh")
    task.arguments = [resources.appendingPathComponent("launch.sh").path] + arguments
    task.currentDirectoryURL = resources
    task.standardInput = FileHandle.nullDevice
    task.standardOutput = output
    task.standardError = FileHandle.nullDevice
    do { try task.run() } catch { return nil }
    let bytes = output.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    onExit(task.terminationStatus)
    guard task.terminationStatus == 0 else { return nil }
    return String(data: bytes, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
}

private func bootstrapAddress(_ output: String?) -> URL? {
    guard let text = output, let url = URL(string: text),
          url.scheme == "http", url.host == "127.0.0.1", let port = url.port,
          (1...65535).contains(port), url.user == nil, url.password == nil,
          url.path == "/", let key = url.fragment, !key.isEmpty else { return nil }
    return url
}

@MainActor
private final class RuntimePicker: NSObject {
    private let selector = NSPopUpButton(frame: NSRect(x: 0, y: 35, width: 300, height: 28), pullsDown: false)
    private let checks = [("paper", "论文工具"), ("science", "科学计算"), ("typesetter", "LaTeX 排版")].map {
        ($0.0, NSButton(checkboxWithTitle: $0.1, target: nil, action: nil))
    }

    @objc private func updateRoles() {
        for (_, button) in checks { button.isEnabled = selector.indexOfSelectedItem == 1 }
    }

    private func showChoices(docker: Bool, roles: [String]) -> Bool {
        let accessory = NSView(frame: NSRect(x: 0, y: 0, width: 308, height: 66))
        selector.addItems(withTitles: ["本机 Python", "Docker 容器"])
        selector.selectItem(at: docker ? 1 : 0)
        selector.target = self
        selector.action = #selector(updateRoles)
        accessory.addSubview(selector)
        for (i, choice) in checks.enumerated() {
            let (role, button) = choice
            button.frame = NSRect(x: CGFloat(96 * i), y: 2, width: i == 2 ? 116 : 94, height: 25)
            button.state = roles.contains(role) ? .on : .off
            accessory.addSubview(button)
        }
        updateRoles()
        let alert = NSAlert()
        alert.messageText = "切换运行方式"
        alert.informativeText = "应用设置会停止服务并中断运行中的任务，请先保存工作。\n\nDocker 需先启动 Docker Desktop。首次构建会联网下载所选工具。容器数据卷与本机项目分开存储，切换时不会迁移项目。"
        alert.accessoryView = accessory
        alert.addButton(withTitle: "取消")
        alert.addButton(withTitle: "应用并重启")
        return alert.runModal() == .alertSecondButtonReturn
    }

    private func currentProfile() -> [String: Any] {
        let url = stateDirectory.appendingPathComponent("setup-profile.json")
        guard let data = try? Data(contentsOf: url),
              let profile = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        return profile
    }

    func configuration() -> [String]? {
        let profile = currentProfile()
        let roles = profile["roles"] as? [String] ?? ["workbench", "paper", "science"]
        let docker = profile["mode"] as? String == "local-docker"
        guard showChoices(docker: docker, roles: roles) else { return nil }
        let selected = ["workbench"] + checks.compactMap { $0.1.state == .on ? $0.0 : nil }
        let useDocker = selector.indexOfSelectedItem == 1
        if useDocker == docker && (!useDocker || selected == roles) { return nil }
        var arguments = useDocker ? ["--mode=local-docker", "--roles=" + selected.joined(separator: ",")]
                                  : ["--mode=local-python"]
        if let path = profile["projectsDir"] as? String, !path.isEmpty { arguments.append("--library=" + path) }
        return arguments
    }
}

private enum MacTool: String {
    case r, typst, xelatex

    var title: String {
        switch self {
        case .r: return "R 4.6.2"
        case .typst: return "Typst 0.15.2"
        case .xelatex: return "BasicTeX 2026（含 XeLaTeX）"
        }
    }

    var description: String {
        if self == .typst {
            return "从 PyPI 下载并核验约 30 MB 的安装文件。仅在当前工作台的 Python 环境中安装 pip 和 Typst，完成后自动检测。"
        }
        let source = self == .r ? "CRAN 下载 R" : "CTAN 下载 BasicTeX"
        return "从 \(source)，核验文件和签名后安装到这台 Mac。系统会请你输入管理员凭据，安装可能更新现有版本。请先保存工作，完成后会自动检测。"
    }

    func install() -> String {
        guard let resources = Bundle.main.resourceURL else { return "unavailable" }
        let task = Process()
        let output = Pipe()
        task.executableURL = resources.appendingPathComponent("python/bin/python3")
        task.arguments = ["-IB", resources.appendingPathComponent("mac_dependencies.py").path,
                          rawValue, stateDirectory.path]
        task.currentDirectoryURL = stateDirectory
        task.standardInput = FileHandle.nullDevice
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        do { try task.run() } catch { return "error" }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        task.waitUntilExit()
        guard task.terminationStatus == 0, let result = String(data: data, encoding: .utf8)?
            .trimmingCharacters(in: .whitespacesAndNewlines),
            ["installed", "unavailable", "cancelled", "error"].contains(result) else { return "error" }
        return result
    }
}

private final class Desktop: NSObject, NSApplicationDelegate {
    private let serviceQueue = DispatchQueue(label: "io.github.frrrrred.sciauto.launcher")
    private var window: NSWindow!
    private var browser: WKWebView!
    private var statusItem: NSStatusItem!
    private let progress = NSProgressIndicator()
    private let label = NSTextField(labelWithString: "")
    private let actions = NSStackView()
    private var overlay: NSView!
    private var bootstrap: URL?
    private var launching = false
    private var stopping = false
    private var installing = false
    private var checkedInstallClick = false
    private var loaded = false
    private var attempt = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        if smoke && !isolatedSmokeState() { finishTest("expected a fresh isolated state directory") }
        let values = try? Bundle.main.bundleURL.resourceValues(forKeys: [.volumeIsReadOnlyKey])
        if values?.volumeIsReadOnly == true {
            if smoke { finishTest("read-only application volume") }
            let alert = NSAlert()
            alert.messageText = "请先安装 SCIAuto"
            alert.informativeText = "请将 SCIAuto 拖到「应用程序」文件夹，推出磁盘映像后再打开。"
            alert.runModal()
            NSApp.terminate(nil)
            return
        }
        buildWindow()
        buildMenus()
        showWindow()
        if smoke {
            DispatchQueue.main.asyncAfter(deadline: .now() + 140) { finishTest("application timeout") }
        }
        start()
    }

    private func buildWindow() {
        let frame = NSRect(x: 0, y: 0, width: 1180, height: 780)
        window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "SCIAuto"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 720, height: 530)
        window.center()
        window.setFrameAutosaveName("SCIAutoWorkbench")
        let config = WKWebViewConfiguration()
        if smoke { config.websiteDataStore = .nonPersistent() }
        installRuntimeBridge(config.userContentController)
        browser = WKWebView(frame: frame, configuration: config)
        browser.navigationDelegate = self
        browser.uiDelegate = self
        browser.allowsBackForwardNavigationGestures = true
        browser.autoresizingMask = [.width, .height]
        let content = NSView(frame: frame)
        content.addSubview(browser)
        window.contentView = content

        let cover = NSVisualEffectView(frame: browser.bounds)
        cover.material = .windowBackground
        cover.blendingMode = .withinWindow
        cover.autoresizingMask = [.width, .height]
        overlay = cover
        content.addSubview(cover)
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        let title = NSTextField(labelWithString: "SCIAuto")
        title.font = .systemFont(ofSize: 23, weight: .semibold)
        progress.style = .spinning
        progress.controlSize = .small
        progress.isDisplayedWhenStopped = false
        label.textColor = .secondaryLabelColor
        label.alignment = .center
        label.maximumNumberOfLines = 3
        label.lineBreakMode = .byWordWrapping
        let line = NSStackView(views: [progress, label])
        line.orientation = .horizontal
        actions.orientation = .horizontal
        actions.addArrangedSubview(NSButton(title: "重试", target: self, action: #selector(retry)))
        actions.addArrangedSubview(NSButton(title: "查看启动记录", target: self, action: #selector(showLogs)))
        let panel = NSStackView(views: [icon, title, line, actions])
        panel.orientation = .vertical
        panel.alignment = .centerX
        panel.spacing = 14
        panel.translatesAutoresizingMaskIntoConstraints = false
        cover.addSubview(panel)
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 72), icon.heightAnchor.constraint(equalToConstant: 72),
            label.widthAnchor.constraint(lessThanOrEqualToConstant: 520),
            panel.centerXAnchor.constraint(equalTo: cover.centerXAnchor),
            panel.centerYAnchor.constraint(equalTo: cover.centerYAnchor)
        ])
    }

    private func command(_ title: String, _ action: Selector, _ shortcut: String = "") -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: shortcut)
        item.target = self
        return item
    }

    private func appMenu() -> NSMenu {
        let menu = NSMenu(title: "SCIAuto")
        menu.addItem(command("打开工作台", #selector(showWindow)))
        menu.addItem(command("在浏览器中打开", #selector(showBrowser)))
        menu.addItem(.separator())
        menu.addItem(command("环境管理…", #selector(settings), ","))
        menu.addItem(command("切换运行方式…", #selector(changeMode)))
        menu.addItem(command("显示本机数据目录", #selector(showData)))
        menu.addItem(.separator())
        menu.addItem(command("停止服务并退出…", #selector(quit), "q"))
        return menu
    }

    private func buildMenus() {
        let bar = NSMenu()
        let edit = NSMenu(title: "编辑")
        for (title, action, key) in [("撤销", "undo:", "z"), ("重做", "redo:", "Z"),
                                    ("剪切", "cut:", "x"), ("复制", "copy:", "c"),
                                    ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")] {
            edit.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        let windows = NSMenu(title: "窗口")
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windows.addItem(command("打开工作台", #selector(showWindow), "1"))
        for menu in [appMenu(), edit, windows] {
            let item = NSMenuItem()
            item.submenu = menu
            bar.addItem(item)
        }
        NSApp.mainMenu = bar
        NSApp.windowsMenu = windows
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(systemSymbolName: "atom", accessibilityDescription: "SCIAuto")
        statusItem.button?.toolTip = "SCIAuto"
        statusItem.menu = appMenu()
    }

    @objc private func showWindow() {
        NSApp.activate(ignoringOtherApps: true)
        window.deminiaturize(nil)
        window.makeKeyAndOrderFront(nil)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        if loaded && !stopping {
            browser.evaluateJavaScript("window.dispatchEvent(new Event('focus'))", completionHandler: nil)
        }
    }

    @objc private func showData() { NSWorkspace.shared.open(stateDirectory) }
    @objc private func showLogs() {
        let file = stateDirectory.appendingPathComponent("startup.log")
        if !NSWorkspace.shared.open(file) { showData() }
    }
    @objc private func showBrowser() {
        if let url = bootstrap { NSWorkspace.shared.open(url) } else { showWindow() }
    }
    @objc private func settings() {
        showWindow()
        guard loaded else { return }
        browser.evaluateJavaScript("""
            if (location.pathname !== "/settings/environment") {
              const state = {...history.state};
              const parts = location.pathname.split("/");
              if (parts[1] === "project" && parts[2]) {
                state.sciautoSelection = {projectId: parts[2], chatId: parts[3] === "chat" ? parts[4] || "" : ""};
              }
              history.pushState(state, "", "/settings/environment");
            }
            window.dispatchEvent(new PopStateEvent("popstate", {state: history.state}));
            """, completionHandler: nil)
    }

    private func confirm(_ title: String, _ info: String, _ action: String, testingTypst: Bool = false) -> Bool {
        showWindow()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = info
        alert.addButton(withTitle: "取消")
        alert.addButton(withTitle: action)
        if smoke && testingTypst {
            let button = alert.buttons[verifyTypst ? 1 : 0]
            let click = Timer(timeInterval: 0.25, target: button, selector: #selector(NSButton.performClick(_:)),
                              userInfo: nil, repeats: false)
            RunLoop.main.add(click, forMode: .modalPanel)
        }
        return alert.runModal() == .alertSecondButtonReturn
    }

    @MainActor @objc private func changeMode() {
        guard !smoke, !launching, !stopping, !installing, NSApp.modalWindow == nil else { return }
        showWindow()
        let picker = RuntimePicker()
        let arguments = withExtendedLifetime(picker) { picker.configuration() }
        if let arguments = arguments { start(configuration: arguments) }
    }

    private func stage(_ text: String) {
        overlay.isHidden = false
        actions.isHidden = true
        progress.startAnimation(nil)
        label.stringValue = text
    }

    @objc private func retry() { start() }

    private func start(configuration: [String]? = nil, skipUnavailableDocker: Bool = false) {
        guard !launching, !stopping else { return }
        attempt += 1
        launching = true
        loaded = false
        bootstrap = nil
        stage(configuration?.contains("--mode=local-docker") == true ? "正在构建 Docker 环境…" : "正在准备本机工作台…")
        serviceQueue.async {
            if let options = configuration {
                var unavailable = false
                if !skipUnavailableDocker && runLauncher(["--quiet", "--stop"], onExit: { unavailable = $0 == 69 }) == nil {
                    let canSwitch = unavailable && options.contains("--mode=local-python")
                    DispatchQueue.main.async { self.stopFailed(canSwitch ? options : nil) }
                    return
                }
                guard runLauncher(["--quiet", "--configure"] + options) != nil else {
                    DispatchQueue.main.async { self.failed("切换失败，请检查运行环境后重试。") }
                    return
                }
            }
            let url = bootstrapAddress(runLauncher(["--native-url"]))
            DispatchQueue.main.async { self.connect(url) }
        }
    }

    private func stopFailed(_ localOptions: [String]?) {
        guard !stopping else { return }
        if let options = localOptions,
           confirm("无法连接 Docker，仍要切换到本机 Python？",
                   "原容器可能仍在运行。切换后请在 Docker Desktop 中检查并停止旧容器。原有数据卷会保留。",
                   "切换到本机") {
            launching = false
            start(configuration: options, skipUnavailableDocker: true)
            return
        }
        failed("未能确认原服务已停止，运行方式未更改。请查看启动记录后重试。")
    }

    private func connect(_ url: URL?) {
        guard !stopping else { return }
        guard let url = url else {
            failed("工作台未能启动。请查看启动记录，或从菜单切换运行方式。")
            return
        }
        bootstrap = url
        stage("正在载入工作台…")
        browser.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func failed(_ message: String) {
        if stopping { return }
        if smoke { stop(testFailure: message); return }
        attempt += 1
        launching = false
        loaded = false
        progress.stopAnimation(nil)
        label.stringValue = message
        overlay.isHidden = false
        actions.isHidden = false
    }

    @objc private func quit() { NSApp.terminate(nil) }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard window != nil else { return .terminateNow }
        if installing {
            showWindow()
            let notice = NSAlert()
            notice.messageText = "请先等待安装完成"
            notice.informativeText = "安装完成后工作台会自动复检，再退出可避免中断配置。"
            notice.runModal()
            return .terminateCancel
        }
        if stopping { return .terminateLater }
        guard confirm("停止服务并退出 SCIAuto？", "运行中的任务可能中断。若希望任务继续运行，请取消并关闭窗口，之后可从菜单栏或程序坞重新打开。", "停止并退出") else { return .terminateCancel }
        stop()
        return .terminateLater
    }

    private func stop(testFailure: String? = nil) {
        guard !stopping else { return }
        stopping = true
        stage("正在停止本机服务…")
        serviceQueue.async {
            let success = runLauncher(["--quiet", "--stop"]) != nil
            DispatchQueue.main.async {
                if smoke { finishTest(testFailure ?? (success ? nil : "service did not stop")) }
                let quit = success || self.confirm("无法确认服务已停止，仍要退出应用？",
                    "后台服务或容器可能仍在运行。你可以取消退出，查看启动记录后重试。",
                    "仅退出应用")
                if !quit {
                    self.stopping = false
                    self.failed("停止服务失败，请查看启动记录。")
                }
                NSApp.reply(toApplicationShouldTerminate: quit)
            }
        }
    }
}

extension Desktop: WKScriptMessageHandler, WKScriptMessageHandlerWithReply {
    private static let runtimeCards = ["python", "docker", "r", "tex_typst", "container_sidecars"]

    private func installRuntimeBridge(_ controller: WKUserContentController) {
        let runtimeIDs = "['" + Self.runtimeCards.joined(separator: "','") + "']"
        // Keep the native handler out of the page's JavaScript world. The shared
        // DOM signals intent only during a real click on the matching card.
        let trustedClicks = """
        (() => {
          const cards = \(runtimeIDs);
          const tools = ['r', 'xelatex', 'typst'];
          let pending, dependency;
          window.addEventListener('click', event => {
            pending = null;
            dependency = null;
            if (!event.isTrusted || event.button !== 0) return;
            const install = event.target?.closest?.('button[data-install-dependency]');
            if (install && !install.disabled && install.closest('[data-environment-detail]')) {
              dependency = {event, tool: install.getAttribute('data-install-dependency')};
              setTimeout(() => { dependency = null; }, 0);
              return;
            }
            const control = event.target?.closest?.('button[data-configure-environment]');
            if (!control || control.disabled) return;
            const id = control.getAttribute('data-configure-environment');
            if (!cards.includes(id)) return;
            pending = {event, id};
            setTimeout(() => { if (pending?.event === event) pending = null; }, 0);
          }, true);
          for (const tool of tools) {
            window.addEventListener('sciauto:install:' + tool, request => {
              if (dependency?.tool !== tool || !dependency.event.eventPhase) return;
              dependency = null;
              request.preventDefault();
              const done = detail => window.dispatchEvent(new CustomEvent('sciauto:result:' + tool, {detail}));
              window.webkit.messageHandlers.installDependency.postMessage(tool).then(done, () => done('error'));
            }, true);
          }
          for (const id of cards) {
            window.addEventListener('sciauto:runtime:' + id, request => {
              if (pending?.id !== id || !pending.event.eventPhase) return;
              pending = null;
              window.webkit.messageHandlers.runtimePicker.postMessage(id);
              request.preventDefault();
            }, true);
          }
        })();
        """
        let publicBridge = """
        (() => {
          const cards = \(runtimeIDs);
          function openRuntimePicker(id) {
            if (!cards.includes(id)) return false;
            return !window.dispatchEvent(new Event('sciauto:runtime:' + id, {cancelable: true}));
          }
          function installDependency(tool) {
            if (!['r', 'xelatex', 'typst'].includes(tool)) return Promise.resolve('unavailable');
            return new Promise(resolve => {
              const name = 'sciauto:result:' + tool;
              const done = event => resolve(event.detail);
              window.addEventListener(name, done, {once:true});
              if (window.dispatchEvent(new Event('sciauto:install:' + tool, {cancelable:true}))) {
                window.removeEventListener(name, done);
                resolve('unavailable');
              }
            });
          }
          Object.defineProperty(window, 'sciautoDesktop', {
            value: Object.freeze({platform: 'darwin', openRuntimePicker, installDependency})
          });
        })();
        """
        controller.add(self, contentWorld: .defaultClient, name: "runtimePicker")
        controller.addScriptMessageHandler(self, contentWorld: .defaultClient, name: "installDependency")
        controller.addUserScript(WKUserScript(source: trustedClicks, injectionTime: .atDocumentStart,
                                               forMainFrameOnly: true, in: .defaultClient))
        controller.addUserScript(WKUserScript(source: publicBridge, injectionTime: .atDocumentStart,
                                               forMainFrameOnly: true))
    }

    @MainActor
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        let origin = message.frameInfo.securityOrigin
        guard loaded, !launching, !stopping, window.isKeyWindow, message.webView === browser,
              message.name == "installDependency", message.frameInfo.isMainFrame, local(browser.url),
              origin.protocol == "http", origin.host == "127.0.0.1", origin.port == bootstrap?.port,
              let id = message.body as? String, let tool = MacTool(rawValue: id) else {
            replyHandler("unavailable", nil)
            return
        }
        if smoke && tool != .typst { replyHandler("unavailable", nil); return }
        if smoke { checkedInstallClick = true }
        guard !installing, NSApp.modalWindow == nil else { replyHandler("busy", nil); return }
        if tool == .r && ProcessInfo.processInfo.operatingSystemVersion.majorVersion < 14 {
            replyHandler("unavailable", nil)
            return
        }
        guard confirm("安装 \(tool.title)？", tool.description, "下载并安装", testingTypst: tool == .typst) else {
            replyHandler("cancelled", nil)
            return
        }
        guard !smoke || verifyTypst else { replyHandler("cancelled", nil); return }
        installing = true
        serviceQueue.async {
            let result = tool.install()
            DispatchQueue.main.async {
                self.installing = false
                replyHandler(result, nil)
            }
        }
    }

    @MainActor
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard !smoke, loaded, window.isKeyWindow, message.webView === browser,
              message.name == "runtimePicker", message.frameInfo.isMainFrame, local(browser.url),
              let id = message.body as? String, Self.runtimeCards.contains(id) else { return }
        let origin = message.frameInfo.securityOrigin
        guard origin.protocol == "http", origin.host == "127.0.0.1", origin.port == bootstrap?.port else { return }
        changeMode()
    }
}

extension Desktop: WKNavigationDelegate {
    private func local(_ url: URL?) -> Bool {
        guard let target = url, let base = bootstrap else { return false }
        return target.scheme == base.scheme && target.host == base.host && target.port == base.port
            && target.user == nil && target.password == nil
    }

    private func navigationPolicy(_ action: WKNavigationAction, _ url: URL,
                                  trusted: Bool) -> WKNavigationActionPolicy {
        let scheme = url.scheme ?? ""
        let inline = ["blob", "data"].contains(scheme)
        if action.shouldPerformDownload {
            return trusted && (local(url) || inline) ? .download : .cancel
        }
        if local(url) { return .allow }
        if action.targetFrame?.isMainFrame == false && ["blob", "data", "about"].contains(scheme) { return .allow }
        return .cancel
    }

    private func openExternalLink(_ url: URL) {
        guard ["https", "http"].contains(url.scheme ?? ""), url.user == nil, url.password == nil else { return }
        NSWorkspace.shared.open(url)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        let trusted = action.sourceFrame.isMainFrame && local(webView.url)
        let policy = navigationPolicy(action, url, trusted: trusted)
        decisionHandler(policy)
        if policy == .cancel, trusted, action.navigationType == .linkActivated {
            openExternalLink(url)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard response.isForMainFrame else { decisionHandler(.allow); return }
        guard local(response.response.url) else { decisionHandler(.cancel); return }
        let http = response.response as? HTTPURLResponse
        let disposition = http?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased()
        decisionHandler(response.canShowMIMEType && disposition?.hasPrefix("attachment") != true ? .allow : .download)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard launching, local(webView.url) else { return }
        checkPage(attempt, remaining: 100)
    }

    private func checkPage(_ generation: Int, remaining: Int) {
        guard generation == attempt, launching, !stopping else { return }
        guard remaining > 0 else { failed("工作台载入超时，请检查本机服务后重试。"); return }
        let script = """
        !!sessionStorage.getItem('sciauto.window') && !location.hash &&
        !document.getElementById('sciauto-startup') &&
        [...document.querySelectorAll('#root button')].some(b => b.getClientRects().length > 0)
        """
        browser.evaluateJavaScript(script) { result, _ in
            guard generation == self.attempt, self.launching, !self.stopping else { return }
            if (result as? Bool) == true {
                self.progress.stopAnimation(nil)
                self.overlay.isHidden = true
                self.launching = false
                self.loaded = true
                if smoke { self.checkProjectAccess() }
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                    self.checkPage(generation, remaining: remaining - 1)
                }
            }
        }
    }

    private func checkProjectAccess() {
        let script = """
        const api = window.sciautoDesktop;
        if (api?.platform !== 'darwin' || typeof api.openRuntimePicker !== 'function' ||
            typeof api.installDependency !== 'function' || window.webkit?.messageHandlers?.installDependency ||
            (await api.installDependency('typst')) !== 'unavailable' ||
            window.webkit?.messageHandlers?.runtimePicker || api.openRuntimePicker('docker')) return false;
        const key = sessionStorage.getItem('sciauto.window');
        if (!key) return false;
        const response = await fetch('/local/projects', {
          method: 'POST', headers: {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
          body: '{}', cache: 'no-store'
        });
        return response.ok && Array.isArray(await response.json());
        """
        browser.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
            if case .success(let valid) = result, (valid as? Bool) == true {
                self.awaitSnapshot(.home)
            }
            else { self.stop(testFailure: "project request failed") }
        }
    }

    private enum SmokePage: String {
        case home = "mac-workbench.png"
        case environment = "mac-environment.png"
        case tools = "mac-tools.png"
        case readyTools = "mac-tools-ready.png"

        var ready: String {
            switch self {
            case .home:
                return """
                visible('main[data-empty-stage="true"] .sciauto-composer-dock [data-composer-send]') &&
                document.querySelector('[data-ctrlk-trigger] .sciauto-kbd')?.textContent === '⌘K'
                """
            case .environment:
                return """
                location.pathname === '/settings/environment' &&
                ['python', 'r', 'docker'].every(id =>
                  visible('[data-surface="settings"] [data-doctor-matrix] button[data-environment-check="' + id + '"]'))
                """
            case .tools:
                return """
                visible('button[data-install-dependency="typst"]') &&
                !document.querySelector('button[data-install-dependency="typst"]').disabled
                """
            case .readyTools:
                return """
                visible('[data-environment-check="r"] .sciauto-led-ok') &&
                document.querySelector('[data-environment-check="tex_typst"]')?.innerText.includes('2 / 2') &&
                !document.querySelector('button[data-install-dependency="typst"]')
                """
            }
        }
    }

    private func awaitSnapshot(_ page: SmokePage, remaining: Int = 100) {
        guard smoke, !stopping else { return }
        guard remaining > 0 else { stop(testFailure: "page not ready for \(page.rawValue)"); return }
        let script = """
        const visible = selector => {
          const element = document.querySelector(selector);
          return element && element.getClientRects().length && getComputedStyle(element).visibility === 'visible';
        };
        if (!(\(page.ready))) return false;
        await document.fonts.ready;
        await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
        const key = sessionStorage.getItem('sciauto.window');
        return !!key && !location.hash && !document.body.innerText.includes(key);
        """
        browser.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
            if case .success(let ready) = result, (ready as? Bool) == true {
                self.capture(page)
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    self.awaitSnapshot(page, remaining: remaining - 1)
                }
            }
        }
    }

    private func capture(_ page: SmokePage) {
        guard smoke, !stopping, local(browser.url) else {
            stop(testFailure: "unexpected capture context")
            return
        }
        let config = WKSnapshotConfiguration()
        config.afterScreenUpdates = true
        browser.takeSnapshot(with: config) { image, error in
            guard error == nil,
                  let frame = image?.cgImage(forProposedRect: nil, context: nil, hints: nil),
                  frame.width >= 640, frame.height >= 400,
                  let png = NSBitmapImageRep(cgImage: frame).representation(using: .png, properties: [:]),
                  png.count > 12_000 else {
                self.stop(testFailure: "missing or empty \(page.rawValue)")
                return
            }
            do {
                try png.write(to: stateDirectory.appendingPathComponent(page.rawValue), options: .withoutOverwriting)
            } catch {
                self.stop(testFailure: "cannot save \(page.rawValue)")
                return
            }
            if page == .home {
                self.settings()
                self.awaitSnapshot(.environment)
            } else if page == .environment {
                let open = "document.querySelector('button[data-environment-check=\"tex_typst\"]').click()"
                self.browser.evaluateJavaScript(open) { _, _ in self.awaitSnapshot(.tools) }
            } else if page == .tools {
                self.exerciseInstallButton()
            } else {
                print("Verified Typst click, native approval and 2/2 typesetters ready")
                self.stop()
            }
        }
    }

    private func exerciseInstallButton() {
        guard smoke, !stopping else { return }
        let script = """
        (() => {
          const r = document.querySelector('button[data-install-dependency="typst"]').getBoundingClientRect();
          return [r.x + r.width / 2, r.y + r.height / 2];
        })()
        """
        browser.evaluateJavaScript(script) { result, _ in
            guard let xy = result as? [NSNumber], xy.count == 2 else {
                self.stop(testFailure: "missing Typst button")
                return
            }
            let view = self.browser!
            let y = view.isFlipped ? xy[1].doubleValue : view.bounds.height - xy[1].doubleValue
            let point = view.convert(NSPoint(x: xy[0].doubleValue, y: y), to: nil)
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                if let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                        timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: self.window.windowNumber,
                        context: nil, eventNumber: 1, clickCount: 1, pressure: 1) {
                    self.window.sendEvent(event)
                }
            }
            if verifyTypst {
                self.awaitSnapshot(.readyTools, remaining: 400)
            } else {
                self.waitForCancellation()
            }
        }
    }

    private func waitForCancellation(remaining: Int = 60) {
        guard smoke, !stopping else { return }
        let script = "document.querySelector('[data-environment-detail]')?.innerText.includes('已取消')"
        browser.evaluateJavaScript(script) { result, _ in
            if self.checkedInstallClick && (result as? Bool) == true {
                print("Verified Typst click, native cancellation and automatic recheck")
                self.stop()
            } else if remaining == 0 {
                self.stop(testFailure: self.checkedInstallClick ? "missing cancellation" : "native click missed")
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                    self.waitForCancellation(remaining: remaining - 1)
                }
            }
        }
    }

    private func navigationFailed(_ error: Error) {
        let failure = error as NSError
        if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled { return }
        failed("无法连接本机工作台，请重试。")
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        navigationFailed(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        failed("页面进程已停止。重新载入工作台不会重启计算服务。")
    }
}

extension Desktop: WKUIDelegate, WKDownloadDelegate {
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if action.targetFrame == nil && local(action.request.url) { webView.load(action.request) }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, local(webView.url) else { completionHandler(nil); return }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = !parameters.allowsDirectories
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        if frame.isMainFrame && local(webView.url) && !smoke {
            let alert = NSAlert()
            alert.messageText = "SCIAuto"
            alert.informativeText = message
            alert.runModal()
        }
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(!smoke && frame.isMainFrame && local(webView.url) && confirm("SCIAuto", message, "确定"))
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        guard frame.isMainFrame, local(webView.url), !smoke else { completionHandler(nil); return }
        let panel = NSAlert()
        panel.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 330, height: 24))
        field.stringValue = defaultText ?? ""
        panel.accessoryView = field
        panel.window.initialFirstResponder = field
        panel.addButton(withTitle: "确定")
        panel.addButton(withTitle: "取消")
        completionHandler(panel.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard !smoke else { completionHandler(nil); return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        guard !smoke, (error as NSError).code != NSURLErrorCancelled else { return }
        let alert = NSAlert()
        alert.messageText = "文件未保存"
        alert.informativeText = "请检查目标文件夹权限，或换一个文件名再试。"
        alert.runModal()
    }
}

private let application = NSApplication.shared
private let desktop = Desktop()
application.setActivationPolicy(.regular)
application.delegate = desktop
application.run()
