// Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/Key.qml
// Lysview Pure, modified 2026-12-29: Keep automatic entry quiet and ignore presses spanning a changed action.
// See SOURCES.md and NOTICE.txt for authors and licenses.
import QtQuick 2.0
import "Theme.js" as T

Rectangle {
    id: key
    property string label: ""
    property bool sunrise: false
    property bool compact: false
    property bool secondary: false
    signal tapped()
    height: compact ? 82 : 96
    radius: compact ? 18 : 22
    color: !enabled ? T.disabled : secondary ? (press.pressed ? "#34475E" : T.disabled)
                                   : sunrise ? (press.pressed ? T.iceDown : T.ice)
                                          : (press.pressed ? T.lilacDown : T.lilac)
    Text {
        anchors.centerIn: parent
        text: key.label
        color: !key.enabled ? T.muted : key.secondary ? T.secondary : T.ink
        font.pixelSize: key.compact ? 28 : 32
        font.bold: true
    }
    MouseArea {
        id: press
        anchors.fill: parent
        property string pressedLabel: ""
        onPressed: pressedLabel = key.label
        onCanceled: pressedLabel = ""
        onClicked: {
            var accept = key.enabled && key.visible && pressedLabel !== "" && pressedLabel === key.label
            pressedLabel = ""
            if (accept) key.tapped()
        }
    }
}
