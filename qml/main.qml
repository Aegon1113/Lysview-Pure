// Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/main.qml
// Lysview Pure, modified 2026-12-28: Replace dashboard tiles with the wired CarPlay flow, failure states and local clock.
// See SOURCES.md and NOTICE.txt for authors and licenses.
import QtQuick 2.0
import "Theme.js" as T

Item {
    id: plane
    width: 768; height: 1024
    property int safeX: 0
    property int safeY: 0
    property int safeWidth: 0
    property int safeHeight: 0
    property int freeY: 0
    property int layoutState: 0
    property int car: 0
    property int size: 0
    property int live: 0
    property int videoLocked: 0
    onVideoLockedChanged: if (videoLocked) waiting = false
    property int pictureHeight: 0
    property bool full: layoutState === 4
    property bool showing: full && live === 2
    property bool waiting: false
    signal fullScreenAsked()
    signal command(int what, int value)

    onFullChanged: if (!full) { waiting = false; command(2, 0) }
    onCarChanged: if (car !== 1) waiting = false

    // 06:00 inclusive to 16:00 exclusive in the unit's local time.
    // Align the next tick to the wall clock, not the instant the page opened.
    property date localTime: new Date()
    property bool sunrise: localTime.getHours() >= 6 && localTime.getHours() < 16
    function syncClock() { localTime = new Date() }
    Timer {
        objectName: "clock"
        running: panel.visible
        repeat: true
        interval: 60000 - plane.localTime.getSeconds() * 1000 - plane.localTime.getMilliseconds()
        onTriggered: plane.syncClock()
    }

    property string headline: {
        if (car === -3) return "请停用 Pure"
        if (car === -2) return "车机版本不兼容"
        if (car === -1) return "无法启用投屏"
        if (videoLocked) return "视频已停用"
        if (live === -4) return "视频暂时不可用"
        if (live === -3) return "未收到画面"
        if (live === -2) return "车机未响应"
        if (live === -1) return "无法获取画面"
        if (live === 1) return "正在连接"
        if (waiting) return "等待 iPhone"
        return "CarPlay"
    }
    property string detail: {
        if (car === -3) return "原厂参数恢复情况未知，请检查车机。"
        if (car === -2) return "当前软件版本不支持全屏投屏。"
        if (car === -1) return "请检查车机状态后重试。"
        if (videoLocked) return "请退出应用后重试。"
        if (car === 0) return "正在识别车机…"
        if (live === -3) return "请重新连接 iPhone 后重试。"
        if (live < 0) return "请稍后重试。"
        if (live === 1) return "正在等待 iPhone 画面…"
        if (waiting) return "请用 USB 线连接 iPhone，连接后自动投屏。"
        if (car === 1) return full ? "请先开启 CarPlay，再用 USB 线连接 iPhone。" : "进入全屏后，\n用 USB 线连接 iPhone。"
        return !full || size === 2 ? "iPhone 已连接" : "iPhone 已连接。若画面较小，请重新插拔。"
    }
    property string actionLabel: {
        if (car < 0) return "暂不可用"
        if (videoLocked) return "已停用"
        if (car === 0) return "识别中…"
        if (!full) return "进入全屏"
        if (live === 1 || waiting) return "取消连接"
        if (live < 0) return "重试"
        return "开启 CarPlay"
    }

    Rectangle {
        id: box
        objectName: "box"
        x: plane.safeX; y: plane.freeY
        width: plane.safeWidth; height: plane.safeY + plane.safeHeight - y
        visible: width > 0 && height > 0 && (plane.full || plane.layoutState === 3) && plane.live !== 3
        enabled: visible
        clip: true
        color: plane.showing ? "black" : T.surface

        Item {
            id: panel
            anchors.fill: parent
            visible: !plane.showing
            onVisibleChanged: if (visible) plane.syncClock()
            property bool tall: plane.full && height >= 600
            property bool slim: height < 300
            property int photoWidth: tall ? width : Math.max(0, Math.min(height, width - 350))
            property int start: tall ? 48 : photoWidth + 32
            property int available: Math.max(0, width - start - (tall ? 48 : 32))

            // A single native-width texture. No background source or clock during handoff.
            Image {
                id: lake
                objectName: "lake"
                width: panel.photoWidth
                height: panel.tall ? panel.height - 248 : width
                y: panel.tall ? 0 : Math.round((panel.height - height) / 2)
                fillMode: Image.PreserveAspectCrop
                clip: true
                asynchronous: true
                cache: false
                smooth: true
                source: panel.visible && width > 0 ?
                            (plane.sunrise ? "sunrise.png" : "sunset.png") : ""
            }
            Rectangle {
                visible: panel.tall
                width: lake.width
                height: Math.round(lake.height * 0.37)
                y: lake.height - height
                gradient: Gradient {
                    GradientStop { position: 0; color: T.fadeStart }
                    GradientStop { position: 0.60; color: T.fadeMid }
                    GradientStop { position: 1; color: T.surface }
                }
            }
            Text {
                id: title
                objectName: "headline"
                text: plane.headline; color: T.text
                x: panel.start; width: panel.available
                y: panel.tall ? parent.height - 338 : Math.max(4, Math.round((parent.height - 264) / 2))
                horizontalAlignment: panel.tall ? Text.AlignHCenter : Text.AlignLeft
                font.pixelSize: panel.tall ? 52 : panel.slim ? 30 : 36
                font.bold: true
            }
            Text {
                objectName: "message"
                text: plane.detail; color: T.secondary
                font.pixelSize: panel.tall ? 26 : panel.slim ? 20 : 24
                x: panel.start; width: panel.available
                y: title.y + title.height + (panel.slim ? 6 : 16)
                horizontalAlignment: panel.tall ? Text.AlignHCenter : Text.AlignLeft
                wrapMode: Text.Wrap
            }
            Key {
                objectName: "action"
                compact: !panel.tall
                sunrise: plane.sunrise
                x: panel.tall ? 64 : panel.start
                width: panel.tall ? parent.width - 128 : panel.available
                height: panel.tall ? 96 : panel.slim ? 66 : 82
                anchors.bottom: parent.bottom
                anchors.bottomMargin: panel.tall ? 58 : Math.max(8, Math.round((parent.height - 264) / 2))
                enabled: panel.visible && plane.car > 0 && !plane.videoLocked
                label: plane.actionLabel
                onTapped: {
                    if (!plane.full) { plane.fullScreenAsked(); return }
                    if (plane.live === 1 || plane.waiting) { plane.waiting = false; plane.command(2, 0); return }
                    plane.waiting = plane.car === 1
                    plane.command(1, 1)
                    plane.command(2, 1)
                }
            }
        }
        Text {
            objectName: "again"; text: "重新插拔 iPhone 即可使用全屏"
            anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 62
            visible: plane.showing && plane.size === 1 && plane.pictureHeight > 0 && plane.pictureHeight < 600
            color: T.secondary; font.pixelSize: 26
        }
        MouseArea {
            objectName: "touch"; anchors.fill: parent
            enabled: plane.showing && !plane.videoLocked; onPressed: plane.command(3, 1)
        }
    }
}
