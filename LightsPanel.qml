import QtQuick
import qs.Commons
import qs.Ui

// Card content. All state and writes live on `widget` (BarWidget.qml); this
// file only lays them out.
Item {
  id: root

  property var widget: null

  readonly property color fg: Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.4)
  readonly property var cfg: widget.current(widget.shown)
  readonly property bool hasDevices: widget.presentDevices.length > 0
  // When the card drives several devices that disagree, nothing is shown as
  // picked, so any choice reads as "apply this to all of them".
  readonly property bool mixedEffect: differs("effect")
  readonly property bool mixedColor: differs("color")
  readonly property bool animated: !!cfg.effect && cfg.effect !== "static"
  // Rainbow and cycle bring their own colors.
  readonly property bool usesColor: cfg.effect !== "rainbow" && cfg.effect !== "cycle" && cfg.effect !== "wave"

  readonly property var effectLabels: ({
    static: "Fixa", breathe: "Respirar", wave: "Onda", rainbow: "Arco-íris", cycle: "Ciclo"
  })

  readonly property var swatches: [
    "#ffffff", "#ff2020", "#ff7a00", "#ffd000",
    "#30e030", "#00e0d0", "#2070ff", "#8a2be2", "#ff40b0"
  ]

  function hex(c) {
    var q = Qt.color(c)
    function h(v) { var s = Math.round(v * 255).toString(16); return s.length < 2 ? "0" + s : s }
    return "#" + h(q.r) + h(q.g) + h(q.b)
  }

  function sameColor(a, b) { return hex(a) === hex(b) }

  function differs(key) {
    var t = widget.targets
    for (var i = 1; i < t.length; i++)
      if (widget.current(t[i])[key] !== widget.current(t[0])[key]) return true
    return false
  }

  implicitHeight: col.implicitHeight

  component Hint: Text {
    width: parent ? parent.width : 0
    wrapMode: Text.Wrap
    textFormat: Text.PlainText
    color: root.dim
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
  }

  Flickable {
    anchors.fill: parent
    contentWidth: width
    contentHeight: col.implicitHeight
    boundsBehavior: Flickable.StopAtBounds
    clip: true

    Column {
      id: col
      width: parent.width
      spacing: Style.spacing.rowGap

      Hint {
        visible: !root.hasDevices
        text: root.widget.loaded ? "Nenhum dispositivo de luz encontrado." : "Procurando dispositivos…"
      }

      // Tudo · Notebook · Mouse · Teclado. With labels they overflow the card
      // once every group is connected; then only the icons are shown (the
      // hidden copy measures the labeled width).
      ButtonGroup {
        id: tabsMeasure
        visible: false
        fontSize: Style.font.bodySmall
        options: root.widget.tabs.map(function(g) {
          return { value: g, label: root.widget.groupLabels[g], icon: root.widget.groupIcons[g] }
        })
      }

      ButtonGroup {
        readonly property bool compact: tabsMeasure.implicitWidth > col.width
        visible: root.widget.tabs.length > 1
        anchors.horizontalCenter: parent.horizontalCenter
        foreground: root.fg
        fontSize: Style.font.bodySmall
        focusable: false
        value: root.widget.activeTab
        options: root.widget.tabs.map(function(g) {
          var label = root.widget.groupLabels[g]
          return { value: g, label: compact ? "" : label, icon: root.widget.groupIcons[g], tooltip: compact ? label : "" }
        })
        onChanged: function(v) { root.widget.tab = v }
      }

      // Inside Notebook: all of its lights together, or one of them.
      ButtonGroup {
        visible: root.widget.activeTab === "notebook" && root.widget.notebookDevices.length > 1
        anchors.horizontalCenter: parent.horizontalCenter
        foreground: root.fg
        fontSize: Style.font.bodySmall
        focusable: false
        value: root.widget.notebookDevices.indexOf(root.widget.part) >= 0 ? root.widget.part : "all"
        options: [{ value: "all", label: "Todas", icon: "󰌵" }].concat(root.widget.notebookDevices.map(function(d) {
          return { value: d, label: root.widget.deviceLabels[d], icon: root.widget.deviceIcons[d] }
        }))
        onChanged: function(v) { root.widget.part = v }
      }

      Hint {
        visible: root.widget.targets.length > 1
        text: "Aplica a mesma mudança em " + root.widget.targets.map(function(d) {
          return root.widget.deviceLabels[d].toLowerCase()
        }).join(", ")
      }

      PanelSeparator { visible: root.hasDevices; width: parent.width; foreground: root.fg }

      Toggle {
        visible: root.hasDevices
        width: parent.width
        label: "Ligado"
        foreground: root.fg
        checked: !!root.cfg.on
        onClicked: root.widget.change({ on: !root.cfg.on })
      }

      Column {
        width: parent.width
        spacing: Style.spacing.rowGap
        visible: root.hasDevices && !!root.cfg.on

        PanelSectionHeader {
          visible: root.usesColor
          text: root.mixedColor ? "COR · DIFERENTES" : "COR"
          foreground: root.fg
        }

        Toggle {
          visible: root.usesColor
          width: parent.width
          label: "Cor do tema"
          description: "Acompanha a cor de destaque do tema do Omarchy, também quando o tema muda"
          foreground: root.fg
          checked: !!root.cfg.theme && !root.differs("theme")
          onClicked: root.widget.change(root.cfg.theme && !root.differs("theme") ? { theme: false } : { theme: true, color: root.widget.accent })
        }

        Flow {
          visible: root.usesColor
          width: parent.width
          spacing: Style.spacing.controlGap

          Repeater {
            model: root.swatches

            delegate: Rectangle {
              required property var modelData
              required property int index
              readonly property bool picked: !root.mixedColor && !root.cfg.theme && root.sameColor(modelData, root.cfg.color || "#ffffff")

              width: Style.spacing.controlHeight * 0.8
              height: width
              radius: width / 2
              color: modelData
              border.width: picked ? Math.max(2, Style.space(3)) : 1
              border.color: picked ? root.fg : Util.alpha(root.fg, 0.25)

              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.widget.change({ color: root.hex(modelData), theme: false })
              }
            }
          }
        }

        SliderRow {
          id: hue
          visible: root.usesColor
          width: parent.width
          bar: root.widget.bar
          foreground: root.fg
          label: "Tom"
          minimum: 0
          maximum: 359
          step: 1
          value: Math.max(0, Qt.color(root.cfg.color || "#ffffff").hsvHue * 360)
          valueText: ""
          onMoved: function(v) { root.widget.change({ color: root.hex(Qt.hsva(v / 360, 1, 1, 1)), theme: false }) }

          // A strip of the hue spectrum under the slider.
          Rectangle {
            width: parent.width
            height: Math.max(3, Style.space(4))
            radius: height / 2
            gradient: Gradient {
              orientation: Gradient.Horizontal
              GradientStop { position: 0.0; color: "#ff0000" }
              GradientStop { position: 0.17; color: "#ffff00" }
              GradientStop { position: 0.33; color: "#00ff00" }
              GradientStop { position: 0.5; color: "#00ffff" }
              GradientStop { position: 0.67; color: "#0000ff" }
              GradientStop { position: 0.83; color: "#ff00ff" }
              GradientStop { position: 1.0; color: "#ff0000" }
            }
          }
        }

        SliderRow {
          width: parent.width
          bar: root.widget.bar
          foreground: root.fg
          label: "Brilho"
          valueText: Math.round(liveValue) + "%"
          minimum: 5
          maximum: 100
          step: 5
          value: root.cfg.brightness || 0
          onMoved: function(v) { root.widget.change({ brightness: Math.round(v) }) }
        }

        PanelSectionHeader {
          visible: root.widget.shownEffects.length > 1
          text: root.mixedEffect ? "EFEITO · DIFERENTES" : "EFEITO"
          foreground: root.fg
        }

        ButtonGroup {
          visible: root.widget.shownEffects.length > 1
          foreground: root.fg
          fontSize: Style.font.bodySmall
          focusable: false
          value: root.mixedEffect ? "" : (root.cfg.effect || "static")
          options: root.widget.shownEffects.map(function(e) {
            return { value: e, label: root.effectLabels[e] || e }
          })
          onChanged: function(v) { root.widget.change({ effect: v }) }
        }

        SliderRow {
          visible: root.animated
          width: parent.width
          bar: root.widget.bar
          foreground: root.fg
          label: "Velocidade"
          minimum: 1
          maximum: 10
          step: 1
          value: root.cfg.speed || 5
          onReleased: function(v) { root.widget.change({ speed: Math.round(v) }) }
        }
      }

      Repeater {
        model: Object.keys(root.widget.lastErrors)

        delegate: Hint {
          required property var modelData
          text: root.widget.deviceLabels[modelData] + ": " + root.widget.lastErrors[modelData]
          color: Color.urgent
        }
      }

    }
  }
}
