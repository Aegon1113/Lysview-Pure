/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/view.h
 * Lysview Pure, modified 2026-12-28: Source attribution only.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* view.h - what the C++ files of the app share */
#pragma once
#include "qt_min.h"
#include "unit.h"

inline void *operator new(unsigned int, void *p) { return p; }

extern const QMetaObject *const qobject_meta_import __asm__("__imp_?staticMetaObject@QObject@@2UQMetaObject@@B");

/* shell.cpp */
class ViewShell;
ViewShell *shell_start(QQuickView *view);            /* before the QML is loaded */
void shell_qml_loaded(ViewShell *shell);             /* after it */
