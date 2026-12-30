// Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/qml/main.qml
// Lysview Pure, modified 2026-12-30: Mark connection faults and allow a confirmed short window to request full view.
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
    property int sessionWanted: 0
    // The shell owns automatic entry. Rebinding this page must never start a second projection.
    property int autoWaiting: 0
    property int refreshState: 0
    property int sourceWidth: 0
    property int sourceHeight: 0
    property int pictureHeight: 0
    property bool full: layoutState === 4
    property bool validArea: safeWidth > 0 && safeHeight > 0 && safeX >= 0 && safeY >= 0 &&
                             safeX + safeWidth <= width && safeY + safeHeight <= height &&
                             freeY >= safeY && freeY < safeY + safeHeight
    // During a layout handoff the shell reports LIVE_PAUSED, even when
    // the window already has the final dimensions.
    property bool fullGranted: full && live !== 3 && validArea && freeY === safeY && safeWidth === 748 && safeHeight === 856
    // A requested size is only a preference. Use the visible decoded source and a presented frame.
    property int shortGrant: 0
    property bool requestArea: shortGrant === 1 && full && validArea && safeWidth === 748 && safeHeight === 480 &&
                               !sessionWanted && live !== 3 && !videoLocked && car > 0
    property bool nativeSource: sourceWidth === 748 && sourceHeight === 856
    property bool activeRequest: sessionWanted === 1 && live >= 0 && live < 3 && !videoLocked
    property bool frameReady: activeRequest && live === 2 && car === 2 && nativeSource && pictureHeight === 856
    property bool preview: layoutState === 3 && validArea && frameReady
    property bool showing: preview || (fullGranted && frameReady)
    property bool entering: autoWaiting === 1 && !sessionWanted && car >= 0 && live >= 0 && live < 3 && !videoLocked
    property bool canPrepare: !entering && layoutState === 3 && validArea && car === 1 && live === 0 &&
                              !sessionWanted && !videoLocked
    property bool waiting: activeRequest && car === 1
    property bool connecting: activeRequest && car === 2 && !showing
    property bool otherSource: connecting && sourceWidth > 0 && sourceHeight > 0 && !nativeSource
    property bool stale: live === -5 && sessionWanted === 1 && car === 2 && !videoLocked
    signal fullScreenAsked()
    signal command(int what, int value)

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
        if (videoLocked === 2) return "等待画面恢复"
        if (videoLocked) return "视频已停用"
        if (car === 0) return "等待 CarPlay 连接"
        if (stale) return "画面未更新"
        if (live === -4) return "视频暂时不可用"
        if (live === -3) return "未收到画面"
        if (live === -2) return "车机未响应"
        if (live === -1) return "无法获取画面"
        if (full && !fullGranted) return "等待全屏区域"
        if (connecting && refreshState === 1) return "正在重新获取画面"
        if (connecting && refreshState > 1) return "等待重新连接"
        if (otherSource) return "等待全屏信号"
        if (connecting || (entering && car === 2)) return "正在连接 CarPlay"
        if (waiting || entering) return "等待 CarPlay 连接"
        return "CarPlay"
    }
    property string detail: {
        if (car === -3) return "原厂参数恢复情况未知，请检查车机。"
        if (car === -2) return "当前软件版本不支持全屏投屏。"
        if (car === -1) return "投屏服务不可用，请关闭并重新打开 Pure。〔C1〕"
        if (videoLocked === 2) return "图形处理尚未完成，完成后自动恢复。"
        if (videoLocked) return "请退出应用后重试。"
        if (car === 0) return "正在识别车机，请稍候。"
        if (stale) return "收到新画面后会自动恢复，也可重新连接投屏。"
        if (live === -4) return "解码器暂不可用，请稍后重试。〔V4〕"
        if (live === -2) return "投屏请求未获应答，请稍后重试。〔C2〕"
        if (live === -3) return "请确认 iPhone 上已启用 CarPlay，然后重试。"
        if (live < 0) return "请稍后重试。"
        if (requestArea && entering) return "正在申请 748×856 全屏，请稍候。"
        if (requestArea) return "车机当前仅分配 748×480 区域。请重新申请全屏。"
        if (full && !fullGranted) return "等待车机提供 748×856 显示区域。"
        if (connecting && refreshState === 1) return "请保持 USB 连接，等待原生 748×856。"
        if (connecting && refreshState > 1) {
            var reason = refreshState === 2 ? "未收到有效的视频信号。" :
                         refreshState === 3 ? "未收到可用的全屏首帧。" :
                         refreshState === 4 ? "本次投屏已暂停。" : "车机未响应投屏请求。"
            return reason + "\n请断开 USB 线，看到连接提示后再插入。"
        }
        if (otherSource && live === 0) return "当前信号为 " + sourceWidth + "×" + sourceHeight + "。请断开 USB 线，\n看到连接提示后再插入。"
        if (otherSource) return "当前 " + sourceWidth + "×" + sourceHeight + "，等待原生 748×856。"
        if (entering) return full ? "请稍候，连接后自动进入。" : "正在打开全屏，请稍候。"
        if (waiting && size !== 2) return "请稍候，看到连接提示后再接入 iPhone。"
        if (waiting) return "请用 USB 线接入 iPhone，随后自动进入。"
        if (connecting) return nativeSource ? "已连接，等待首帧显示。" : "正在等待 iPhone 响应。"
        if (!full) return car === 1 ? "打开全屏后，\n用 USB 线连接 iPhone。" : "iPhone 已连接。"
        return "自动连接已暂停。"
    }
    property string actionLabel: {
        if (car < 0) return "暂不可用"
        if (videoLocked) return "已停用"
        if (car === 0) return "识别中…"
        if (entering) return ""
        if (!full || requestArea) return "进入全屏"
        if (connecting || waiting) return "取消连接"
        if (!fullGranted) return "等待全屏"
        if (stale) return "重新连接"
        if (live < 0) return "重试"
        return "继续连接"
    }

    Rectangle {
        id: box
        objectName: "box"
        x: plane.safeX; y: plane.freeY
        width: plane.safeWidth; height: plane.safeY + plane.safeHeight - y
        visible: plane.validArea && (plane.full || plane.layoutState === 3) && plane.live !== 3
        enabled: visible
        clip: true
        // A missed render during a layout transition still has the tile's normal surface.
        color: T.surface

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
                y: panel.tall ? parent.height - 338 : Math.max(4, Math.round((parent.height - (action.visible ? 264 : 142)) / 2))
                horizontalAlignment: panel.tall ? Text.AlignHCenter : Text.AlignLeft
                font.pixelSize: panel.tall ? 52 : panel.slim || text.length > 8 ? 30 : 36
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
                id: action
                objectName: "action"
                visible: !plane.entering && plane.car > 0 && !plane.videoLocked
                secondary: plane.full && (plane.connecting || plane.waiting)
                compact: !panel.tall || secondary
                sunrise: plane.sunrise
                x: panel.tall ? (parent.width - width) / 2 : panel.start
                width: panel.tall ? (secondary ? 228 : parent.width - 128) : panel.available
                height: panel.tall && !secondary ? 96 : panel.slim ? 66 : 82
                anchors.bottom: parent.bottom
                anchors.bottomMargin: panel.tall ? 58 : Math.max(8, Math.round((parent.height - 264) / 2))
                enabled: visible && panel.visible && plane.car > 0 && !plane.videoLocked &&
                         (plane.layoutState === 3 || plane.requestArea || plane.fullGranted || plane.connecting || plane.waiting)
                label: plane.actionLabel
                onTapped: {
                    if (!enabled || !visible) return
                    if (plane.canPrepare) { plane.command(4, 1); return }
                    if (plane.layoutState === 3 || plane.requestArea) { plane.fullScreenAsked(); return }
                    if (plane.connecting || plane.waiting) { plane.command(2, 0); return }
                    if (!plane.fullGranted) return
                    if (plane.stale) { plane.command(5, 1); return }
                    plane.command(1, 1)
                    plane.command(2, 1)
                }
            }
        }
        MouseArea {
            objectName: "touch"; anchors.fill: parent
            visible: plane.fullGranted && plane.frameReady
            enabled: visible
            onPressed: plane.command(3, 1)
        }
        MouseArea {
            objectName: "previewTap"; anchors.fill: parent
            visible: plane.preview && box.visible
            enabled: visible
            property bool held: false
            onPressed: held = false
            onPressAndHold: {
                held = true
                if (enabled && plane.preview) plane.command(5, 1)
            }
            onClicked: if (!held && plane.preview) plane.fullScreenAsked()
        }
    }
}
