import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

// Bar icon for the lights of the Avell keyboard and lightbar, the Logitech
// mouse and the Aula F75 keyboard. Clicking opens a card with color, brightness and effect; "Tudo junto"
// sends the same change to every device. lights-helper.py does the device I/O,
// remembers the state and puts it back after a reboot, resume or replug.
BarWidget {
  id: root
  moduleName: "ajukas.lights"

  readonly property int reapplySec: Math.max(10, Number(setting("reapplySec", 30)))
  // Minutes the screen stays locked before every light goes off (0: never).
  readonly property int lockOffMin: Math.max(0, Number(setting("lockOffMin", 15)))
  readonly property bool sessionLocked: !!(bar && bar.sessionLocked)
  property bool forcedOff: false
  readonly property string helper: String(Qt.resolvedUrl("lights-helper.py")).replace(/^file:\/\//, "")

  readonly property var deviceOrder: ["keyboard", "lightbar", "mouse", "aula"]
  readonly property var deviceLabels: ({ keyboard: "Teclado", lightbar: "Lightbar", mouse: "Mouse", aula: "Aula F75" })
  readonly property var deviceIcons: ({ keyboard: "󰌌", lightbar: "󰛨", mouse: "󰍽", aula: "󰌌" })

  // Card tabs: "Tudo" drives every light, "Notebook" the Avell's own lights
  // (keyboard, lightbar and whatever gets added there), "Mouse" the mouse and
  // "Teclado" the external keyboard.
  readonly property var groupDevices: ({ all: deviceOrder, notebook: ["keyboard", "lightbar"], mouse: ["mouse"], external: ["aula"] })
  readonly property var groupLabels: ({ all: "Tudo", notebook: "Notebook", mouse: "Mouse", external: "Teclado" })
  readonly property var groupIcons: ({ all: "󰌵", notebook: "󰌢", mouse: "󰍽", external: "󰌌" })

  property var devices: ({})
  property var config: ({})
  property var effects: ({})
  property bool loaded: false
  property string tab: "all"
  // Inside the Notebook tab: "all" or a single notebook device.
  property string part: "all"
  property var lastErrors: ({})

  // Changes the user just made, shown until the helper confirms them so the
  // controls do not jump back while a write is still queued.
  property var overrides: ({})

  readonly property var presentDevices: deviceOrder.filter(function(d) { return devices[d] && devices[d].present })
  readonly property bool anyOn: presentDevices.some(function(d) { return current(d).on })

  function presentIn(group) {
    return groupDevices[group].filter(function(d) { return presentDevices.indexOf(d) >= 0 })
  }

  // "Tudo" only makes sense next to at least two groups that are connected.
  readonly property var tabs: {
    var g = ["notebook", "mouse", "external"].filter(function(x) { return presentIn(x).length > 0 })
    return g.length > 1 ? ["all"].concat(g) : g
  }
  readonly property string activeTab: tabs.indexOf(tab) >= 0 ? tab : (tabs[0] || "all")
  readonly property var notebookDevices: presentIn("notebook")

  // The devices the card's controls write to.
  readonly property var targets: activeTab === "notebook" && notebookDevices.indexOf(part) >= 0
    ? [part] : presentIn(activeTab)

  // The device whose values the card shows: the first of the targets.
  readonly property string shown: targets[0] || presentDevices[0] || "keyboard"

  // Effects every target supports.
  readonly property var shownEffects: {
    var list = null
    for (var i = 0; i < targets.length; i++) {
      var e = effects[targets[i]] || []
      list = list === null ? e.slice() : list.filter(function(x) { return e.indexOf(x) >= 0 })
    }
    return list && list.length ? list : ["static"]
  }

  // Devices with "Cor do tema" on follow the Omarchy accent, also when the
  // theme changes while the shell is running or was closed.
  readonly property string accent: {
    var c = Color.accent
    function h(v) { var s = Math.round(v * 255).toString(16); return s.length < 2 ? "0" + s : s }
    return "#" + h(c.r) + h(c.g) + h(c.b)
  }
  onAccentChanged: followTheme()

  function followTheme() {
    if (!loaded) return
    var devs = presentDevices.filter(function(d) {
      return current(d).theme && current(d).color !== accent
    })
    if (devs.length > 0) change({ color: accent }, devs)
  }

  function current(device) {
    return Object.assign({}, config[device] || {}, overrides[device] || {})
  }

  // ---------------------------------------------------------------- writes

  function change(changes, devs) {
    devs = devs || targets
    var o = Object.assign({}, overrides)
    var p = Object.assign({}, pending)
    for (var i = 0; i < devs.length; i++) {
      o[devs[i]] = Object.assign({}, o[devs[i]] || {}, changes)
      p[devs[i]] = Object.assign({}, p[devs[i]] || {}, changes)
    }
    overrides = o
    pending = p
    debounce.restart()
  }

  // Sliders emit on every pixel and the mouse takes seconds per write, so
  // changes pile up in `pending` (merged per device) while a write runs and
  // only the latest values go out once it finishes. Devices waiting on the
  // same changes go out in one call.
  property var pending: ({})
  property var commandQueue: []

  function flush() {
    if (cmdProc.running || commandQueue.length > 0) return
    var p = pending
    pending = ({})
    var batches = {}
    for (var d in p) {
      var json = JSON.stringify(p[d])
      batches[json] = (batches[json] || []).concat([d])
    }
    for (var key in batches)
      runCommand(["set", batches[key].join(","), key])
  }

  function runCommand(args) {
    commandQueue = commandQueue.concat([args])
    if (!cmdProc.running) nextCommand()
  }

  function nextCommand() {
    if (commandQueue.length === 0) {
      if (Object.keys(pending).length > 0) flush()
      else refresh()
      return
    }
    var args = commandQueue[0]
    commandQueue = commandQueue.slice(1)
    cmdProc.devs = args[0] === "set" ? args[1].split(",") : deviceOrder
    cmdProc.command = ["python3", helper].concat(args)
    cmdProc.running = true
  }

  // Each call reports only on its own devices; keep the others' errors.
  function commandDone(text, devs) {
    var result = parse(text)
    if (!result || !result.errors) return
    var e = Object.assign({}, lastErrors)
    for (var i = 0; i < devs.length; i++) delete e[devs[i]]
    lastErrors = Object.assign(e, result.errors)
  }

  function reapply() { runCommand(["apply"]) }

  // ---------------------------------------------------------------- status

  function parse(text) {
    try { return JSON.parse(text) } catch (e) { return null }
  }

  function refresh() {
    if (!statusProc.running) statusProc.running = true
  }

  function applyStatus(text) {
    var data = parse(text)
    if (!data) return
    var before = devices
    devices = data.devices || {}
    config = data.config || {}
    effects = data.effects || {}
    forcedOff = !!data.forcedOff
    if (commandQueue.length === 0 && !cmdProc.running && Object.keys(pending).length === 0)
      overrides = ({})
    // Put the saved lights back on startup and when a device comes back:
    // replugged, back online, or the mouse moved between cable and receiver.
    function up(list, d) { return !!(list[d] && list[d].present && list[d].online !== false) }
    function link(list, d) { return list[d] ? list[d].link || "" : "" }
    var appeared = !loaded || deviceOrder.some(function(d) {
      return up(devices, d) && (!up(before, d) || link(devices, d) !== link(before, d))
    })
    loaded = true
    // Left off by a lock the shell did not see end (restart, crash): undo it.
    if (forcedOff && !sessionLocked) runCommand(["release"])
    else if (appeared) reapply()
    followTheme()
  }

  // The Aula F75 drops back to its own effect a few seconds after the last
  // frame, so the helper keeps streaming the saved state while the shell runs.
  Process {
    id: aulaDaemon
    running: true
    command: ["python3", root.helper, "aula-daemon"]
    onExited: aulaRestart.start()
  }

  Timer {
    id: aulaRestart
    interval: 5000
    onTriggered: aulaDaemon.running = true
  }

  Process {
    id: statusProc
    command: ["python3", root.helper, "status"]
    stdout: StdioCollector { onStreamFinished: root.applyStatus(text) }
  }

  Process {
    id: cmdProc
    property var devs: []
    stdout: StdioCollector { onStreamFinished: root.commandDone(text, cmdProc.devs) }
    onExited: Qt.callLater(root.nextCommand)
  }

  Timer {
    id: debounce
    interval: 250
    onTriggered: root.flush()
  }

  Timer {
    interval: root.reapplySec * 1000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  // The mouse's battery node changes when its link drops or comes back; check
  // right away instead of waiting for the next poll.
  Process {
    id: udevWatch
    running: true
    command: ["udevadm", "monitor", "--kernel", "--subsystem-match=power_supply"]
    stdout: SplitParser {
      onRead: function(line) { if (line.indexOf("hidpp_battery") >= 0) udevSettle.restart() }
    }
    onExited: udevRestart.start()
  }

  Timer {
    id: udevSettle
    interval: 1000
    onTriggered: root.refresh()
  }

  Timer {
    id: udevRestart
    interval: 5000
    onTriggered: udevWatch.running = true
  }

  // The ITE controllers forget their colors across suspend. Timers stop while
  // the machine sleeps, so a tick that arrives far too late means a resume.
  Timer {
    property double last: Date.now()
    interval: 5000
    running: true
    repeat: true
    onTriggered: {
      var now = Date.now()
      if (now - last > interval * 4) root.reapply()
      last = now
    }
  }

  // A long screen lock turns every light off without touching the saved
  // state; unlocking puts it back. The helper keeps a flag file, so resume,
  // replug and the Aula daemon keep them off meanwhile.
  onSessionLockedChanged: {
    if (sessionLocked) return
    lockOffTimer.stop()
    if (forcedOff) {
      forcedOff = false
      runCommand(["release"])
    }
  }

  Timer {
    id: lockOffTimer
    interval: root.lockOffMin * 60000
    running: root.sessionLocked && root.lockOffMin > 0 && !root.forcedOff
    onTriggered: {
      root.forcedOff = true
      root.runCommand(["force-off"])
    }
  }

  // ---------------------------------------------------------------- bar

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // The bar forwards unhandled double-clicks to its background, which toggles
  // bar transparency; take them here so a quick open/close is two clicks.
  MouseArea {
    anchors.fill: parent
    acceptedButtons: Qt.LeftButton
    onDoubleClicked: function(mouse) {
      mouse.accepted = true
      card.open = !card.open
    }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.anyOn ? "󰌵" : "󰌶"
    dimmed: root.presentDevices.length === 0
    tooltipText: root.presentDevices.length === 0 ? "Iluminação · nenhum dispositivo"
      : "Iluminação · " + root.presentDevices.map(function(d) {
          return root.deviceLabels[d] + (root.current(d).on ? " " + root.current(d).brightness + "%" : " desligado")
        }).join(" · ")
    onPressed: function(b) {
      if (b === Qt.LeftButton) card.open = !card.open
      // Middle click: everything on or off at once.
      else if (b === Qt.MiddleButton) root.change({ on: !root.anyOn }, root.presentDevices)
    }
  }

  PopupCard {
    id: card
    anchorItem: button
    owner: root
    bar: root.bar
    contentWidth: card.fittedContentWidth(Style.space(340))
    contentHeight: card.fittedContentHeight(panel.implicitHeight)

    onOpenChanged: if (open) root.refresh()

    LightsPanel {
      id: panel
      anchors.fill: parent
      widget: root
    }
  }
}
