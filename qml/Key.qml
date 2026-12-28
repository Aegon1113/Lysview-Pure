// Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/Key.qml
// Lysview Pure, modified 2026-12-28: Implement the adaptive dawn and dusk button, including its disabled state.
// See SOURCES.md and NOTICE.txt for authors and licenses.
import QtQuick 2.0
import "Theme.js" as T

Rectangle {
    id: key
    property string label: ""
    property bool sunrise: false
    property bool compact: false
    signal tapped()
    height: compact ? 82 : 96
    radius: compact ? 18 : 22
    color: !enabled ? T.disabled : sunrise ? (press.pressed ? T.iceDown : T.ice)
                                          : (press.pressed ? T.lilacDown : T.lilac)
    Text {
        anchors.centerIn: parent
        text: key.label
        color: key.enabled ? T.ink : T.muted
        font.pixelSize: key.compact ? 28 : 32
        font.bold: true
    }
    MouseArea {
        id: press
        anchors.fill: parent
        onClicked: if (key.enabled && key.visible) key.tapped()
    }
}
