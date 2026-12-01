// Native control window for the Academic Manuscript Reviewer.
//
// A thin presentation layer only. Every action is delegated to the existing
// lifecycle controller (scripts/reviewer_control.sh -> app/reviewer_lifecycle.py),
// which remains authoritative for ownership, shared-model leases and process
// control. This file never signals, starts or stops a process itself, never
// downloads anything and never reads or writes review data.

import AppKit

// MARK: - Configuration

struct LauncherConfig {
    let projectPath: String
    let isolated: Bool
    let controlScript: String
    let mock: Bool

    static func load() -> LauncherConfig {
        let info = Bundle.main.infoDictionary ?? [:]
        let env = ProcessInfo.processInfo.environment
        let project = env["REVIEWER_LAUNCHER_PROJECT"] ?? (info["ReviewerProjectPath"] as? String) ?? ""
        var isolated = (info["ReviewerIsolated"] as? Bool) ?? false
        if let value = env["REVIEWER_LAUNCHER_ISOLATED"] { isolated = (value == "1") }
        // A mock control script may be supplied for interface testing; the
        // window then says so plainly, so it cannot be mistaken for the real one.
        let override = env["REVIEWER_LAUNCHER_CONTROL"]
        let script = override ?? (project as NSString).appendingPathComponent("scripts/reviewer_control.sh")
        return LauncherConfig(projectPath: project, isolated: isolated, controlScript: script, mock: override != nil)
    }
}

// MARK: - Lifecycle controller client

struct ControlResult {
    let exitCode: Int32
    let output: String
    let errorText: String

    var succeeded: Bool { exitCode == 0 }

    var json: [String: Any]? {
        guard let data = output.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return object
    }

    var message: String {
        let text = errorText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { return text }
        return "The lifecycle controller reported an error (exit status \(exitCode)) without a message."
    }
}

final class OutputBox {
    var data = Data()
}

final class ControlClient {
    let config: LauncherConfig

    init(config: LauncherConfig) { self.config = config }

    /// Runs one lifecycle command off the main thread; the completion runs on the main thread.
    func run(_ arguments: [String], completion: @escaping (ControlResult) -> Void) {
        let config = self.config
        DispatchQueue.global(qos: .userInitiated).async {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/bash")
            var args = [config.controlScript] + arguments
            if config.isolated { args.append("--isolated") }
            process.arguments = args
            if !config.projectPath.isEmpty {
                process.currentDirectoryURL = URL(fileURLWithPath: config.projectPath)
            }
            let outPipe = Pipe()
            let errPipe = Pipe()
            process.standardOutput = outPipe
            process.standardError = errPipe
            process.standardInput = FileHandle.nullDevice
            do {
                try process.run()
            } catch {
                let result = ControlResult(exitCode: -1, output: "",
                                           errorText: "The lifecycle controller could not be run: \(error.localizedDescription)")
                DispatchQueue.main.async { completion(result) }
                return
            }
            // Read both pipes concurrently so a large output cannot block the child.
            let outBox = OutputBox()
            let errBox = OutputBox()
            let group = DispatchGroup()
            group.enter()
            DispatchQueue.global().async {
                outBox.data = outPipe.fileHandleForReading.readDataToEndOfFile()
                group.leave()
            }
            group.enter()
            DispatchQueue.global().async {
                errBox.data = errPipe.fileHandleForReading.readDataToEndOfFile()
                group.leave()
            }
            process.waitUntilExit()
            group.wait()
            let result = ControlResult(exitCode: process.terminationStatus,
                                       output: String(data: outBox.data, encoding: .utf8) ?? "",
                                       errorText: String(data: errBox.data, encoding: .utf8) ?? "")
            DispatchQueue.main.async { completion(result) }
        }
    }
}

// MARK: - Small helpers

func dict(_ value: Any?) -> [String: Any] { value as? [String: Any] ?? [:] }
func text(_ value: Any?) -> String { value as? String ?? "" }
func flag(_ value: Any?) -> Bool { value as? Bool ?? false }

func label(_ string: String, size: CGFloat = 13, bold: Bool = false, secondary: Bool = false) -> NSTextField {
    let field = NSTextField(labelWithString: string)
    field.font = bold ? NSFont.boldSystemFont(ofSize: size) : NSFont.systemFont(ofSize: size)
    if secondary { field.textColor = .secondaryLabelColor }
    field.isSelectable = true
    return field
}

func wrappingLabel(_ string: String, size: CGFloat = 12, secondary: Bool = true, width: CGFloat = 480) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString: string)
    field.font = NSFont.systemFont(ofSize: size)
    if secondary { field.textColor = .secondaryLabelColor }
    field.preferredMaxLayoutWidth = width
    field.isSelectable = true
    return field
}

func button(_ title: String, _ target: AnyObject, _ action: Selector) -> NSButton {
    let item = NSButton(title: title, target: target, action: action)
    item.bezelStyle = .rounded
    return item
}

func sameFile(_ a: String, _ b: String) -> Bool {
    if a.isEmpty || b.isEmpty { return false }
    return URL(fileURLWithPath: a).resolvingSymlinksInPath().path == URL(fileURLWithPath: b).resolvingSymlinksInPath().path
}

// MARK: - Window controller

final class AppController: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let config: LauncherConfig
    let client: ControlClient
    var window: NSWindow!

    // Status fields
    let appValue = label("Checking…")
    let modelName = label("Checking…")
    let modelDetail = label("", size: 11, secondary: true)
    let modelStateValue = label("")
    let serverValue = label("")
    let visionValue = label("")

    // Model selection
    let modelPopup = NSPopUpButton(frame: .zero, pullsDown: false)
    var refreshModelsButton: NSButton!
    var switchButton: NSButton!
    let modelCaption = wrappingLabel("")

    // Actions
    var startButton: NSButton!
    var openButton: NSButton!
    var stopButton: NSButton!
    var restartButton: NSButton!
    var stopModelButton: NSButton!
    var stopAllButton: NSButton!
    var refreshButton: NSButton!
    var detailsButton: NSButton!
    let spinner = NSProgressIndicator()
    let activityLabel = wrappingLabel("", size: 12, secondary: true, width: 460)
    let messageLabel = wrappingLabel("", size: 12, secondary: false)

    // State from the lifecycle controller
    var status: [String: Any] = [:]
    var launcher: [String: Any] = [:]
    var catalogue: [String: Any] = [:]
    var statusError: String = ""
    var operation: String? = nil
    var statusInFlight = false
    var modelsInFlight = false
    var timer: Timer?

    init(config: LauncherConfig) {
        self.config = config
        self.client = ControlClient(config: config)
        super.init()
    }

    // MARK: Lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        NSApp.activate(ignoringOtherApps: true)
        if config.projectPath.isEmpty || !FileManager.default.fileExists(atPath: config.controlScript) {
            showMessage("The reviewer project could not be found, so status cannot be read. Rebuild this launcher from the project folder.", error: true)
            updateControls()
            return
        }
        refreshStatus()
        refreshModels()
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            guard let self = self, self.operation == nil else { return }
            self.refreshStatus()
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let operation = operation else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "An action is still in progress"
        alert.informativeText = "\(operation) Closing this window does not cancel it; the reviewer and model are managed independently of this window. Quit anyway?"
        alert.addButton(withTitle: "Keep Window Open")
        alert.addButton(withTitle: "Quit")
        return alert.runModal() == .alertSecondButtonReturn ? .terminateNow : .terminateCancel
    }

    // MARK: Interface construction

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let editItem = NSMenuItem()
        main.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        NSApp.mainMenu = main
    }

    func buildWindow() {
        let title = config.isolated ? "Academic Manuscript Reviewer — Test Instance" : "Academic Manuscript Reviewer"
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 540, height: 480),
                          styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        window.title = title
        window.delegate = self
        window.isReleasedWhenClosed = false

        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 20, right: 24)
        stack.translatesAutoresizingMaskIntoConstraints = false

        stack.addArrangedSubview(label("Academic Manuscript Reviewer", size: 18, bold: true))

        if config.isolated {
            stack.addArrangedSubview(banner("Test instance. Uses its own empty test store and the existing model server; it cannot change or stop the model. Your normal reviewer is not affected.",
                                            colour: .systemOrange))
        }
        if config.mock {
            stack.addArrangedSubview(banner("Interface test: a mock control script is in use. No reviewer or model is started or stopped.",
                                            colour: .systemPurple))
        }

        let modelValue = NSStackView(views: [modelName, modelDetail])
        modelValue.orientation = .vertical
        modelValue.alignment = .leading
        modelValue.spacing = 2

        let grid = NSGridView(views: [
            [label("Reviewer application", secondary: true), appValue],
            [label("AI model", secondary: true), modelValue],
            [label("Model status", secondary: true), modelStateValue],
            [label("Model server", secondary: true), serverValue],
            [label("Vision", secondary: true), visionValue],
        ])
        grid.rowSpacing = 8
        grid.columnSpacing = 16
        grid.column(at: 0).xPlacement = .trailing
        grid.rowAlignment = .firstBaseline
        stack.addArrangedSubview(grid)
        stack.addArrangedSubview(wrappingLabel("Stopping the reviewer does not unload the AI model.", size: 11))

        stack.addArrangedSubview(separator())

        modelPopup.target = self
        modelPopup.action = #selector(modelSelectionChanged(_:))
        modelPopup.autoenablesItems = false
        modelPopup.translatesAutoresizingMaskIntoConstraints = false
        modelPopup.widthAnchor.constraint(equalToConstant: 420).isActive = true
        refreshModelsButton = button("Refresh Models", self, #selector(refreshModelsClicked(_:)))
        refreshModelsButton.toolTip = "Look again for downloaded models. Nothing is loaded or stopped."
        switchButton = button("Switch Model", self, #selector(switchClicked(_:)))
        switchButton.toolTip = "Replace the model in the model server this launcher started with the selected model."
        let modelRow = NSStackView(views: [label("Model"), modelPopup])
        modelRow.orientation = .horizontal
        modelRow.spacing = 8
        stack.addArrangedSubview(modelRow)
        let modelActions = NSStackView(views: [refreshModelsButton, switchButton])
        modelActions.orientation = .horizontal
        modelActions.spacing = 10
        stack.addArrangedSubview(modelActions)
        stack.addArrangedSubview(modelCaption)

        stack.addArrangedSubview(separator())

        startButton = button("Start Reviewer", self, #selector(startClicked(_:)))
        openButton = button("Open Reviewer", self, #selector(openClicked(_:)))
        stopButton = button("Stop Reviewer", self, #selector(stopClicked(_:)))
        restartButton = button("Restart Reviewer", self, #selector(restartClicked(_:)))
        restartButton.toolTip = "Restart the reviewer application only. The model server is not changed."
        stopButton.toolTip = "Stop the reviewer application only. The AI model stays loaded for reuse."
        let actions = NSStackView(views: [startButton, openButton, restartButton, stopButton])
        actions.orientation = .horizontal
        actions.spacing = 10
        stack.addArrangedSubview(actions)

        // Ending a session: Stop All is the prominent choice.
        stopAllButton = button("Stop All", self, #selector(stopAllClicked(_:)))
        stopAllButton.bezelColor = .systemRed
        stopAllButton.font = NSFont.boldSystemFont(ofSize: 13)
        stopAllButton.toolTip = "Stop the reviewer, then the AI model server this launcher started, releasing its memory."
        stopModelButton = button("Stop AI Model", self, #selector(stopModelClicked(_:)))
        let ending = NSStackView(views: [label("End session", secondary: true), stopAllButton, stopModelButton])
        ending.orientation = .horizontal
        ending.spacing = 10
        stack.addArrangedSubview(ending)

        refreshButton = button("Refresh Status", self, #selector(refreshClicked(_:)))
        detailsButton = button("Details…", self, #selector(detailsClicked(_:)))
        refreshButton.controlSize = .small
        detailsButton.controlSize = .small
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        let secondary = NSStackView(views: [refreshButton, detailsButton])
        secondary.orientation = .horizontal
        secondary.spacing = 8
        stack.addArrangedSubview(secondary)
        // Progress has its own row, so a long message wraps instead of pushing
        // the buttons out of the window.
        let progress = NSStackView(views: [spinner, activityLabel])
        progress.orientation = .horizontal
        progress.alignment = .top
        progress.spacing = 8
        stack.addArrangedSubview(progress)
        stack.addArrangedSubview(messageLabel)

        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            content.widthAnchor.constraint(equalToConstant: 540),
        ])
        window.contentView = content
        window.center()
        window.makeKeyAndOrderFront(nil)
        updateControls()
    }

    func banner(_ string: String, colour: NSColor) -> NSTextField {
        let field = wrappingLabel(string, size: 12, secondary: false, width: 488)
        field.drawsBackground = true
        field.backgroundColor = colour.withAlphaComponent(0.18)
        return field
    }

    func separator() -> NSBox {
        let box = NSBox()
        box.boxType = .separator
        box.translatesAutoresizingMaskIntoConstraints = false
        box.widthAnchor.constraint(equalToConstant: 488).isActive = true
        return box
    }

    func setStatus(_ field: NSTextField, _ string: String, colour: NSColor?) {
        let result = NSMutableAttributedString()
        if let colour = colour {
            result.append(NSAttributedString(string: "● ", attributes: [.foregroundColor: colour, .font: NSFont.systemFont(ofSize: 13)]))
        }
        result.append(NSAttributedString(string: string, attributes: [.foregroundColor: NSColor.labelColor, .font: NSFont.systemFont(ofSize: 13)]))
        field.attributedStringValue = result
    }

    func showMessage(_ string: String, error: Bool) {
        messageLabel.stringValue = string
        messageLabel.textColor = error ? .systemRed : .secondaryLabelColor
    }

    // MARK: Reading state

    func refreshStatus(then next: (() -> Void)? = nil) {
        if statusInFlight { next?(); return }
        statusInFlight = true
        client.run(["status"]) { [weak self] result in
            guard let self = self else { return }
            self.statusInFlight = false
            if result.succeeded, let json = result.json {
                self.status = json
                self.launcher = dict(json["launcher"])
                self.statusError = self.launcher.isEmpty ? "The lifecycle controller did not return launcher status fields." : ""
            } else {
                self.status = [:]
                self.launcher = [:]
                self.statusError = result.succeeded ? "The status reply could not be read." : result.message
            }
            self.updateStatusFields()
            self.populateModels()
            self.updateControls()
            next?()
        }
    }

    func refreshModels() {
        if modelsInFlight { return }
        modelsInFlight = true
        updateControls()
        client.run(["models"]) { [weak self] result in
            guard let self = self else { return }
            self.modelsInFlight = false
            if result.succeeded, let json = result.json {
                self.catalogue = json
            } else {
                self.catalogue = [:]
                self.showMessage("Models could not be listed: " + (result.succeeded ? "the reply could not be read." : result.message), error: true)
            }
            self.populateModels()
            self.updateControls()
        }
    }

    var application: [String: Any] { dict(launcher["application"]) }
    var model: [String: Any] { dict(launcher["model"]) }
    var switching: [String: Any] { dict(launcher["switching"]) }
    var appState: String { text(application["state"]) }
    var modelLoaded: Bool { flag(model["loaded"]) }
    var loadedPath: String { text(dict(status["model"])["model"]) }

    func updateStatusFields() {
        if launcher.isEmpty {
            setStatus(appValue, "Unknown", colour: .systemGray)
            modelName.stringValue = "Unknown"
            modelDetail.stringValue = ""
            setStatus(modelStateValue, "Unknown", colour: .systemGray)
            setStatus(serverValue, "Unknown", colour: .systemGray)
            visionValue.stringValue = "Unknown"
            if !statusError.isEmpty { showMessage("Status could not be read. " + statusError, error: true) }
            return
        }
        if operation == nil {
            switch appState {
            case "running":
                setStatus(appValue, flag(application["busy"]) ? "Running — review in progress" : "Running", colour: .systemGreen)
            case "stopped":
                setStatus(appValue, "Stopped", colour: .systemGray)
            case "port occupied":
                setStatus(appValue, "Error — its port is used by another program", colour: .systemRed)
            default:
                setStatus(appValue, "Unknown", colour: .systemGray)
            }
        }

        let name = text(model["name"])
        let quant = text(model["quantisation"])
        let file = text(model["file"])
        let state = text(model["state"])
        if !name.isEmpty {
            modelName.stringValue = name
            modelDetail.stringValue = [quant, file].filter { !$0.isEmpty }.joined(separator: " · ")
        } else if state == "not running" {
            modelName.stringValue = "No model loaded"
            modelDetail.stringValue = ""
        } else {
            modelName.stringValue = "Not reported by the model server"
            modelDetail.stringValue = ""
        }
        switch state {
        case "loaded and available": setStatus(modelStateValue, "Loaded and ready", colour: .systemGreen)
        case "loading or unavailable": setStatus(modelStateValue, "Loading or not responding", colour: .systemOrange)
        default: setStatus(modelStateValue, "Not loaded", colour: .systemGray)
        }
        switch text(model["management"]) {
        case "owned": setStatus(serverValue, "Connected — started by this launcher", colour: .systemGreen)
        case "external": setStatus(serverValue, "Connected — externally managed (never stopped here)", colour: .systemBlue)
        case "service": setStatus(serverValue, "Connected — started by the service script", colour: .systemBlue)
        default: setStatus(serverValue, "Not connected", colour: .systemGray)
        }
        switch text(model["vision"]) {
        case "available": visionValue.stringValue = modelLoaded ? "Available (reported by the model server)" : "—"
        case "unavailable": visionValue.stringValue = modelLoaded ? "Unavailable" : "—"
        default: visionValue.stringValue = modelLoaded ? "Unconfirmed" : "—"
        }
        if operation == nil && !statusError.isEmpty { showMessage(statusError, error: true) }
    }

    func populateModels() {
        let previous = modelPopup.selectedItem?.representedObject as? String
        modelPopup.removeAllItems()
        let menu = modelPopup.menu!
        let models = (catalogue["models"] as? [[String: Any]]) ?? []
        let loaded = loadedPath
        var loadedListed = false

        for entry in models {
            let path = text(entry["model"])
            let isLoaded = !loaded.isEmpty && sameFile(path, loaded)
            if isLoaded { loadedListed = true }
            var title = text(entry["display_name"])
            if title.isEmpty { title = text(entry["label"]) }
            var extras: [String] = []
            let quant = text(entry["quantisation"])
            if !quant.isEmpty { extras.append(quant) }
            if let size = entry["size_bytes"] as? Double, size > 0 { extras.append(String(format: "%.1f GB", size / 1e9)) }
            else if let size = entry["size_bytes"] as? Int, size > 0 { extras.append(String(format: "%.1f GB", Double(size) / 1e9)) }
            if !extras.isEmpty { title += " — " + extras.joined(separator: " · ") }
            if isLoaded { title += "  (loaded)" }
            let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            item.representedObject = path
            item.toolTip = path + "\n" + text(entry["vision_detail"]) + "\nFiles are complete; whether the model loads and works is not confirmed until it has been loaded."
            menu.addItem(item)
        }
        if !loaded.isEmpty && !loadedListed {
            let name = text(model["name"])
            let item = NSMenuItem(title: (name.isEmpty ? URL(fileURLWithPath: loaded).lastPathComponent : name) + "  (loaded; not in the scanned folders)",
                                  action: nil, keyEquivalent: "")
            item.representedObject = loaded
            item.toolTip = loaded
            menu.insertItem(item, at: 0)
        }
        if menu.items.isEmpty {
            let item = NSMenuItem(title: modelsInFlight ? "Looking for models…" : "No compatible local models found", action: nil, keyEquivalent: "")
            item.isEnabled = false
            menu.addItem(item)
        }

        let excluded = ((catalogue["excluded"] as? [[String: Any]]) ?? []).filter { text($0["reason"]) != "configured directory not found" }
        if !excluded.isEmpty {
            menu.addItem(NSMenuItem.separator())
            let header = NSMenuItem(title: "Not selectable", action: nil, keyEquivalent: "")
            header.isEnabled = false
            menu.addItem(header)
            for entry in excluded {
                var name = text(entry["display_name"])
                if name.isEmpty { name = text(entry["label"]) }
                let item = NSMenuItem(title: "   " + name + " — " + text(entry["reason"]), action: nil, keyEquivalent: "")
                item.isEnabled = false
                item.toolTip = text(entry["path"])
                menu.addItem(item)
            }
        }

        // Selection: keep the user's choice if still present, otherwise the loaded model, otherwise the first.
        let choose: (String) -> Bool = { target in
            for item in menu.items where item.isEnabled {
                if let path = item.representedObject as? String, sameFile(path, target) {
                    self.modelPopup.select(item)
                    return true
                }
            }
            return false
        }
        if let previous = previous, choose(previous) {
        } else if !loaded.isEmpty, choose(loaded) {
        } else if let first = menu.items.first(where: { $0.isEnabled && $0.representedObject != nil }) {
            modelPopup.select(first)
        }
    }

    var selectedModelPath: String? { modelPopup.selectedItem?.representedObject as? String }

    var switchAllowed: Bool { flag(switching["allowed"]) }

    var selectionDiffersFromLoaded: Bool {
        guard let selected = selectedModelPath else { return false }
        return !(modelLoaded && sameFile(selected, loadedPath))
    }

    // MARK: Enabling controls

    func updateControls() {
        let busy = operation != nil
        let known = !launcher.isEmpty
        let running = appState == "running"
        let stopped = appState == "stopped"

        if busy {
            spinner.startAnimation(nil)
            activityLabel.stringValue = operation ?? ""
        } else if statusInFlight || modelsInFlight {
            spinner.startAnimation(nil)
            activityLabel.stringValue = "Checking…"
        } else {
            spinner.stopAnimation(nil)
            activityLabel.stringValue = ""
        }

        let loadOnStart = flag(launcher["load_on_start"])
        var canStart = known && stopped && !busy
        if canStart && !modelLoaded && (config.isolated || !loadOnStart || selectedModelPath == nil) { canStart = false }
        startButton.isEnabled = canStart
        openButton.isEnabled = known && running && !busy
        stopButton.isEnabled = known && running && flag(application["can_stop"]) && !busy
        stopButton.toolTip = text(application["stop_note"]).isEmpty ? nil : text(application["stop_note"])
        restartButton.isEnabled = known && running && flag(dict(launcher["restart"])["allowed"]) && !busy
        let modelStop = dict(launcher["model_stop"])
        let stopAll = dict(launcher["stop_all"])
        stopModelButton.isEnabled = known && flag(modelStop["allowed"]) && !busy
        stopModelButton.toolTip = flag(modelStop["allowed"]) ? "Stop the AI model server this launcher started, releasing its memory."
            : (text(modelStop["reason"]).isEmpty ? nil : text(modelStop["reason"]))
        stopAllButton.isEnabled = known && flag(stopAll["allowed"]) && !busy
        stopAllButton.toolTip = flag(stopAll["allowed"]) ? "Stop the reviewer, then the AI model server this launcher started, releasing its memory."
            : (text(stopAll["reason"]).isEmpty ? nil : text(stopAll["reason"]))
        refreshButton.isEnabled = !busy
        detailsButton.isEnabled = true
        refreshModelsButton.isEnabled = !busy && !modelsInFlight
        // Switching is offered only when the controller's shared decision allows it.
        switchButton.isEnabled = known && switchAllowed && !busy && selectedModelPath != nil && selectionDiffersFromLoaded

        modelPopup.isEnabled = known && !busy && (switchAllowed || (loadOnStart && stopped))
        if !known {
            modelCaption.stringValue = ""
        } else if switchAllowed {
            let viaReviewer = text(switching["route"]) == "reviewer"
            modelCaption.stringValue = selectionDiffersFromLoaded
                ? "Selected, not yet loaded: \(modelPopup.titleOfSelectedItem ?? "the selected model"). Loaded now: \(text(model["name"]).isEmpty ? "none" : text(model["name"])). Switch Model loads the selection" + (viaReviewer ? "; the reviewer stays open and reconnects when it is ready." : ".") + " Start and Restart Reviewer always use the loaded model. Loading can take several minutes."
                : "The selected model is the loaded model."
        } else if loadOnStart {
            modelCaption.stringValue = "No model server is running. Start Reviewer loads the selected model. Listed models have complete files; whether one loads and works is not confirmed until it has been loaded."
        } else {
            let prefix = (modelLoaded && selectionDiffersFromLoaded)
                ? "The selection is not loaded and cannot be loaded now. " : ""
            modelCaption.stringValue = prefix + "Model switching is unavailable: " + text(switching["reason"])
        }
        if known && stopped && !modelLoaded && config.isolated {
            modelCaption.stringValue = "The existing model server is not ready, so the test instance cannot start. It is never started from here."
        }

        // Return opens a running reviewer (harmless). It never starts one: a
        // stray Return reaching a newly opened window must not start a reviewer
        // or load a model, so Start needs a deliberate click.
        startButton.keyEquivalent = ""
        openButton.keyEquivalent = running ? "\r" : ""
    }

    // MARK: Actions

    /// Records what delivered each action (mouse, key and which key, or
    /// accessibility), to standard error. Used to investigate actions that ran
    /// without an intended click; it changes no behaviour.
    func logTrigger(_ name: String) {
        let event = NSApp.currentEvent
        var source = "no current event (accessibility or programmatic)"
        if let event = event {
            switch event.type {
            case .keyDown, .keyUp:
                source = "key event keyCode=\(event.keyCode) characters=\(String(reflecting: event.charactersIgnoringModifiers ?? ""))"
            case .leftMouseDown, .leftMouseUp:
                source = "mouse click"
            default:
                source = "event type \(event.type.rawValue)"
            }
        }
        let stamp = ISO8601DateFormatter().string(from: Date())
        FileHandle.standardError.write("[launcher-action] \(stamp) \(name): \(source); app active=\(NSApp.isActive); window key=\(window?.isKeyWindow ?? false)\n".data(using: .utf8)!)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        let stamp = ISO8601DateFormatter().string(from: Date())
        FileHandle.standardError.write("[launcher-action] \(stamp) application became active\n".data(using: .utf8)!)
    }

    func runAction(_ description: String, _ arguments: [String], success: String?, then next: ((ControlResult) -> Void)? = nil) {
        operation = description
        showMessage("", error: false)
        if arguments.first == "start" { setStatus(appValue, "Starting…", colour: .systemOrange) }
        if arguments.first == "stop" || arguments.first == "stop-all" { setStatus(appValue, "Stopping…", colour: .systemOrange) }
        if arguments.first == "restart" { setStatus(appValue, "Restarting…", colour: .systemOrange) }
        updateControls()
        client.run(arguments) { [weak self] result in
            guard let self = self else { return }
            self.operation = nil
            if result.succeeded {
                if let success = success { self.showMessage(success, error: false) }
            } else {
                self.showMessage(result.message, error: true)
            }
            self.refreshStatus {
                if !result.succeeded { self.showMessage(result.message, error: true) }
                next?(result)
            }
        }
    }

    @objc func startClicked(_ sender: Any?) {
        logTrigger("startClicked")
        var arguments = ["start"]
        var description = "Starting the reviewer…"
        // Start loads a model only when no model server is running; replacing a
        // loaded model is Switch Model, a separate action.
        if !config.isolated && !modelLoaded && flag(launcher["load_on_start"]), let selected = selectedModelPath {
            arguments += ["--model", selected]
            description = "Loading the model and starting the reviewer. This can take several minutes…"
        }
        runAction(description, arguments, success: nil) { [weak self] result in
            guard let self = self, result.succeeded else { return }
            self.runAction("Opening the reviewer in your browser…", ["open"], success: "The reviewer is running and has been opened in your browser.")
        }
    }

    @objc func switchClicked(_ sender: Any?) {
        logTrigger("switchClicked")
        guard let selected = selectedModelPath, switchAllowed else { return }
        let name = modelPopup.titleOfSelectedItem ?? "the selected model"
        let alert = NSAlert()
        alert.messageText = "Switch the model server?"
        let viaReviewer = text(switching["route"]) == "reviewer"
        alert.informativeText = "The model server this launcher started will be stopped and “\(name)” will be loaded."
            + (viaReviewer ? " The running reviewer performs the switch and reconnects to the new model; reviews cannot start while it loads." : "")
            + " Loading can take several minutes. Success is reported only when the model server confirms the new model is ready. If loading fails, no model will be available until one is loaded."
        alert.addButton(withTitle: "Switch Model")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runAction("Switching the model server. This can take several minutes…", ["switch-model", "--model", selected],
                  success: "Switched. The model server reports \(name) loaded and ready.") { [weak self] _ in
            self?.refreshModels()
        }
    }

    @objc func restartClicked(_ sender: Any?) {
        logTrigger("restartClicked")
        runAction("Restarting the reviewer application…", ["restart"],
                  success: "The reviewer application restarted. The model server was not changed.")
    }

    @objc func openClicked(_ sender: Any?) {
        logTrigger("openClicked")
        runAction("Opening the reviewer in your browser…", ["open"], success: "Opened in your browser.")
    }

    @objc func stopClicked(_ sender: Any?) {
        logTrigger("stopClicked")
        let stillLoaded = modelLoaded
        runAction("Stopping the reviewer…", ["stop"],
                success: stillLoaded ? "The reviewer has stopped. The AI model is still loaded for reuse; use Stop All or Stop AI Model to release it." : "The reviewer has stopped.")
    }

    @objc func stopModelClicked(_ sender: Any?) {
        logTrigger("stopModelClicked")
        let alert = NSAlert()
        alert.messageText = "Stop the AI model server?"
        alert.informativeText = "The model server this launcher started will be stopped gracefully and its memory released. Loading a model again can take several minutes."
        alert.addButton(withTitle: "Stop AI Model")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runAction("Stopping the AI model server…", ["unload"], success: "The AI model server has stopped and released its memory.")
    }

    @objc func stopAllClicked(_ sender: Any?) {
        logTrigger("stopAllClicked")
        let alert = NSAlert()
        alert.messageText = "Stop the reviewer and the AI model?"
        alert.informativeText = "The reviewer stops first, then the model server this launcher started. Both are stopped gracefully; a model server started elsewhere is left running. Saved reviews are not affected."
        alert.addButton(withTitle: "Stop All")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runAction("Stopping the reviewer, then the AI model server…", ["stop-all"], success: nil) { [weak self] result in
            guard let self = self, result.succeeded else { return }
            self.showMessage(text(result.json?["message"]).isEmpty ? "Stopped." : text(result.json?["message"]), error: false)
        }
    }

    @objc func refreshClicked(_ sender: Any?) {
        logTrigger("refreshClicked")
        showMessage("", error: false)
        refreshStatus()
    }

    @objc func refreshModelsClicked(_ sender: Any?) {
        logTrigger("refreshModelsClicked")
        showMessage("", error: false)
        refreshModels()
    }

    @objc func modelSelectionChanged(_ sender: Any?) {
        updateControls()
    }

    // MARK: Details

    @objc func detailsClicked(_ sender: Any?) {
        logTrigger("detailsClicked")
        var lines: [String] = []
        lines.append("Profile: " + (config.isolated ? "isolated test instance" : "normal") + (config.mock ? " (mock control script)" : ""))
        lines.append("Project: " + config.projectPath)
        lines.append("Control script: " + config.controlScript)
        lines.append("")
        for app in (status["applications"] as? [[String: Any]]) ?? [] {
            let running = flag(app["running"])
            let state = running ? ((flag(app["confirmed"]) || flag(app["owned"])) ? "running" : "port occupied; identity unconfirmed") : "stopped"
            var line = "Reviewer (\(text(app["instance"]))): \(state); " + (flag(app["owned"]) ? "started by this launcher" : "not started by this launcher")
            line += "; " + text(app["address"])
            if let busy = app["busy"] as? Bool { line += busy ? "; busy" : "; idle" }
            lines.append(line)
        }
        let store = text(application["store"])
        if !store.isEmpty { lines.append("Review store: " + store) }
        lines.append("")
        let server = dict(status["model"])
        lines.append("Model server: " + text(status["model_url"]))
        lines.append("Model state: " + text(server["state"]) + "; " + (flag(server["owned"]) ? "started by this launcher" : "not started by this launcher"))
        lines.append("Loaded model file: " + (loadedPath.isEmpty ? "not reported" : loadedPath))
        if let context = server["context"] as? Int { lines.append("Context window per slot: \(context) tokens") }
        lines.append("Vision (server report): " + String(describing: server["vision"] ?? "unconfirmed"))
        if !text(switching["reason"]).isEmpty { lines.append("Model changes: " + text(switching["reason"])) }
        lines.append("")
        let searched = (catalogue["searched"] as? [String]) ?? []
        lines.append("Model folders searched:" + (searched.isEmpty ? " none reported" : ""))
        for folder in searched { lines.append("  " + folder) }
        let excluded = (catalogue["excluded"] as? [[String: Any]]) ?? []
        if !excluded.isEmpty {
            lines.append("Not selectable:")
            for entry in excluded { lines.append("  " + text(entry["path"]) + " — " + text(entry["reason"])) }
        }
        if !statusError.isEmpty { lines.append(""); lines.append("Last status error: " + statusError) }
        lines.append("")
        lines.append("The development instance, model-server address and other advanced settings remain available through the existing control script and the fallback launcher.")

        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 520, height: 260))
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        let textView = NSTextView(frame: scroll.bounds)
        textView.isEditable = false
        textView.isSelectable = true
        textView.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        textView.string = lines.joined(separator: "\n")
        textView.autoresizingMask = [.width]
        scroll.documentView = textView

        let alert = NSAlert()
        alert.messageText = "Details"
        alert.informativeText = "Technical status from the lifecycle controller."
        alert.accessoryView = scroll
        alert.addButton(withTitle: "Close")
        let canUnload = !config.isolated && flag(server["owned"]) && appState != "running"
        if !config.isolated { alert.addButton(withTitle: "Add Model Folder…") }
        if canUnload { alert.addButton(withTitle: "Unload Model") }
        let response = alert.runModal()
        if config.isolated || operation != nil { return }
        if response == .alertSecondButtonReturn {
            addModelFolder()
        } else if response == .alertThirdButtonReturn && canUnload {
            confirmUnload()
        }
    }

    func addModelFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.message = "Choose an existing folder that contains GGUF models. Nothing is downloaded."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        runAction("Adding the model folder…", ["add-directory", "--path", url.path], success: "Model folder added.") { [weak self] result in
            if result.succeeded { self?.refreshModels() }
        }
    }

    func confirmUnload() {
        let alert = NSAlert()
        alert.messageText = "Unload the AI model?"
        alert.informativeText = "This stops the model server that this launcher started. Model servers started elsewhere are never stopped here."
        alert.addButton(withTitle: "Unload")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runAction("Unloading the model…", ["unload"], success: "The model has been unloaded.")
    }
}

// MARK: - Entry point

let sharedApplication = NSApplication.shared
sharedApplication.setActivationPolicy(.regular)
let controller = AppController(config: LauncherConfig.load())
sharedApplication.delegate = controller
sharedApplication.run()
