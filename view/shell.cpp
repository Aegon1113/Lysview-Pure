/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/shell.cpp
 * aaayd/SPAppstore via SensusAuto and SensusMirror. See sls13n/sensus-sdk and sensus-capture.
 * Lysview Pure, modified 2026-12-30: Keep a pending first attachment and revalidate full-screen grants.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* shell.cpp - the app's dealings with the unit's HMI: where on the screen it may draw, and when. Also what goes
 * between the page (qml/) and the rest: the buttons, and how things stand.
 *
 * From SPAppstore, view/shell.cpp, by way of SensusAuto and SensusMirror. The sequence follows sls13n's sensus-sdk.
 *
 * Built with ihu/toolchain.py and no Qt headers, so the object that receives Qt signals has its
 * meta-object written out by hand below (what moc would generate for a class with six slots). */
#include "view.h"

/* ---- meta-object of ViewShell ------------------------------------------------ */

static const struct {
  QByteArrayData data[8];
  char chars[56];
} shell_strings = {
  { /* offset = where the text starts, counted from its own entry */
    { -1, 9, 0, 8 * 16 - 0 * 16 + 0 },       /* 0 "ViewShell" */
    { -1, 6, 0, 8 * 16 - 1 * 16 + 10 },      /* 1 "onWill" */
    { -1, 0, 0, 8 * 16 - 2 * 16 + 17 },      /* 2 "" */
    { -1, 5, 0, 8 * 16 - 3 * 16 + 18 },      /* 3 "onDid" */
    { -1, 7, 0, 8 * 16 - 4 * 16 + 24 },      /* 4 "onFrame" */
    { -1, 6, 0, 8 * 16 - 5 * 16 + 32 },      /* 5 "onFull" */
    { -1, 9, 0, 8 * 16 - 6 * 16 + 39 },      /* 6 "onCommand" */
    { -1, 6, 0, 8 * 16 - 7 * 16 + 49 },      /* 7 "onDraw" */
  },
  "ViewShell\0onWill\0\0onDid\0onFrame\0onFull\0onCommand\0onDraw"
};

static const unsigned shell_data[] = {
  7,        /* revision */
  0,        /* class name */
  0, 0,     /* class info */
  6, 14,    /* methods: count, offset */
  0, 0,     /* properties */
  0, 0,     /* enums */
  0, 0,     /* constructors */
  0,        /* flags */
  0,        /* signal count */
  /* slots: name, argc, parameters, tag, flags (public slot) */
  1, 0, 44, 2, 0x0a,
  3, 0, 45, 2, 0x0a,
  4, 0, 46, 2, 0x0a,
  5, 0, 47, 2, 0x0a,
  6, 0, 48, 2, 0x0a,
  7, 0, 49, 2, 0x0a,
  /* parameters: return type only (QMetaType::Void) */
  43, 43, 43, 43, 43, 43,
  0
};

class ViewShell;
static void shell_static_metacall(QObject *o, QMetaObject::Call c, int id, void **a);
static QMetaObject shell_meta = { { 0 /* QObject's, set at start */, &shell_strings, shell_data, shell_static_metacall, 0, 0 } };

/* ---- the collapsed tile ----------------------------------------------------------- */

/* What the home screen shows while the app's tile is collapsed, or another app is in it, is what the app itself
 * registers: a name and a picture (QIVIBuiltInSystemUI::registerAppDescriptions). The manifest's icons are for the
 * menu. The unit draws the last description over the open app too, so there it has to be empty. (As in sls13n's
 * sensus-capture, MIT licence, whose tile shows both on a car.)
 * The three strings are passed as addresses, and the function called destroys them. Each text has room for 63 bytes. */
typedef void (*register_fn)(void *ui, void *name, void *spoken, void *picture, int slider, unsigned, unsigned, unsigned, int);
static register_fn register_app;
static wchar_t tile_picture[320];

static void put_text(void *at, const wchar_t *s) { new (at) QString(QString::fromWCharArray((const ushort_t *)s, (int)ihu_wcslen(s))); }

static void describe(QIVIBuiltInSystemUI *ui, bool collapsed)
{
  void *text[3];
  if (!register_app) return;
  put_text(&text[0], collapsed ? L"Lysview Pure" : L"");
  put_text(&text[1], L"");
  put_text(&text[2], collapsed ? tile_picture : L"");
  register_app(ui, &text[0], &text[1], &text[2], 0, 0, 0, 0, 0);
  LOG("[view] tile: %s", collapsed ? "name and picture given" : "cleared, the app is open");
}

static bool same(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return *a == *b; }

/* ---- the handshake --------------------------------------------------------------- */

class ViewShell : public QObject {
public:
  QQuickView *const view;

  ViewShell(QQuickView *v, QIVIBuiltInSystemUI *ui)
    : QObject(0), view(v), sysui(ui), timer(0), ticks(0), changing(false), allowed(false), loaded(false), frames(0), blank(0), beat(0),
      described(0), beats(0), seen(0), shown(0), last() {}

  const QMetaObject *metaObject() const override { return &shell_meta; }
  void *qt_metacast(const char *name) override { return name && same(name, "ViewShell") ? this : QObject::qt_metacast(name); }
  int qt_metacall(QMetaObject::Call c, int id, void **a) override
  {
    id = QObject::qt_metacall(c, id, a);
    if (id < 0) return id;
    if (c == QMetaObject::InvokeMetaMethod) {
      if (id < 6) shell_static_metacall(this, c, id, a);
      id -= 6;
    }
    return id;
  }

  QObject *root() { return reinterpret_cast<QObject *>(view->rootObject()); }
  bool set(const char *name, int v)
  {
    QObject *item = root();
    return item && item->setProperty(name, QVariant(v));
  }
  /* This shell owns one QML root. These five properties are written only
   * here, both at transitions and on the status poll. Never cache a failed
   * write, and always publish the first snapshot (including zeroes). */
  enum Field { Wanted, Locked, Link, Size, Live, FieldCount };
  int sent[FieldCount] = { -99, -99, -99, -99, -99 };
  void set(Field key, int v)
  {
    static const char *const names[FieldCount] = { "sessionWanted", "videoLocked", "car", "size", "live" };
    if (sent[key] != v && set(names[key], v)) sent[key] = v;
  }
  void startup(bool resume) { coldOpen = !resume; }
  /* Yield the app's surface until the HMI confirms the new layout. */
  void onWill()
  {
    LOG("[view] notifyWillSetWidgetState");
    entryWill = !changing && entry == REQUESTED;
    unfolding = !changing && last.layoutState == 2 && !parked && !nativeSeen &&
                !cancelled && !grantPending && !carplay_wanted();
    grantWill = grantPending && (!changing || (cameraGrant && grantWill));
    /* No fallback for an initial or overlapping transition, or for an
     * unconfirmed grant. Only a known, unchanged surface can be rechecked. */
    mayRecheck = !changing && confirmed && allowed && surfaceMode() >= SURFACE_TILE &&
                 sameLayout(last, authorized) && entry == IDLE && !reconnectPending && !grantPending;
    if (changing) reconnectPending = false;
    changeAt = GetTickCount();
    stableReads = 0;
    changing = true;
    show();   /* clear both video and opaque QML before acknowledging the HMI */
    described = 0;                                     /* given anew after every change, as the unit may have shown another app */
    watch();
    sysui->reportWillSetWidgetStateCompleted(QIVIBuiltInSystemUI::PausingResultNoCapture);
  }

  /* the change is done: take the new place and report at once */
  void onDid()
  {
    LOG("[view] notifyDidSetWidgetState");
    bool paired = changing;
    bool granted = changing && grantWill && grantPending;
    bool entered = changing && entryWill && entry == REQUESTED;
    bool opened = changing && unfolding;
    entryWill = unfolding = false;
    grantWill = false;
    bool requested = changing && reconnectPending;
    tilePending = reconnectPending = false;
    mayRecheck = false;
    changing = false;
    applyLayout(paired);
    show();
    sysui->reportDidSetWidgetStateCompleted(QIVIBuiltInSystemUI::DrawingResultFirstDrawCompleted);
    if (entry == REQUESTED) {
      if (entered && sameFull() && GetTickCount() - prepareAt < 3000) {
        entry = AUTHORIZED;
        LOG("[native] user preparation confirmed by full layout");
      } else if (entered && (surfaceMode() == SURFACE_TILE || shortWindow()) &&
                 GetTickCount() - prepareAt < 3000 && carplay_live == LIVE_NO &&
                 carplay_entry_clear() && !cancelled) {
        /* Automatic entry and a tap share one three-second grant window.
         * Keep the same request and deadline until the full pair. */
        LOG("[entry] intermediate tile, still awaiting initial full grant");
      } else cancelEntry();
    } else if (entry == AUTHORIZED && !sameFull()) {
      cancelEntry();
    } else if (entry == VISIBLE && sameFull() && !carplay_wanted()) {
      entry = AUTHORIZED; /* HMI opened full view before a request was necessary */
    } else if (entry == IDLE && (coldOpen || opened) && !cancelled && !nativeSeen &&
               !grantPending && !grantWill && !carplay_wanted() && loaded) {
      enterApplication();
    }
    if ((surfaceMode() == SURFACE_OFF || surfaceMode() == SURFACE_TILE) && !parked)
      firstLink = false;
    if (paired && firstLink && parked && detached && sameFull() && !grantPending &&
        !cancelled && entry == IDLE && carplay_priority_clear() && carplay_live == LIVE_NO) {
      /* The app was reopened while the cable was still out. Reuse
       * this real grant rather than asking for another one. */
      detached = returnNeeded = parked = false;
      beginEntry(true);
    }
    driveEntry();
    /* Polling can observe the target rectangle before the grant arrives.
     * Only the actual transition may consume a preview reconnect request. */
    if (requested && surfaceMode() == SURFACE_FULL && reconnectValid() && carplay_priority_clear())
      carplay_reconnect();
    if (grantPending && (cameraGrant || (granted && (surfaceMode() == SURFACE_TILE || shortWindow()))) &&
        !sameFull() && carplay_priority_clear() &&
        GetTickCount() - grantAt < 3000 && carplay_link == LINK_PHONE &&
        carplay_live == LIVE_NO && !screen_failed() && !video_blocked()) {
      /* An intermediate hidden, partial or unpaired layout is not a
       * full grant. Keep waiting without extending the original deadline. */
      if (cameraGrant) LOG("[session] waiting for paired full camera return");
      else LOG("[entry] intermediate tile, still awaiting cable return");
    } else if (grantPending) {
      grantPending = false;
      if (!cameraGrant) set("autoWaiting", 0);
      if (granted && GetTickCount() - grantAt < 3000 && sameFull() &&
          carplay_link == LINK_PHONE && carplay_priority_clear() && !video_blocked() && !screen_failed()) {
        if (cameraGrant) {
          LOG("[session] camera return granted");
          parked = false;
          carplay_granted(1);  /* keep the prepared profile of this same connection */
          set(Wanted, carplay_wanted());
        } else {
          LOG("[session] link return granted");
          startAgain();
        }
      } else {
        if (cameraGrant) LOG("[session] camera return cancelled by incomplete grant");
        else LOG("[session] link return not granted");
      }
    }
    watch();
  }

  /* frameSwapped uses Qt's AutoConnection to this GUI object. The
   * render-thread afterRendering callback never touches QML. Don't wait
   * for another 10 ms tick after an acknowledged first frame. Keep the
   * timer as a fallback, with the same layout and source checks. */
  void onFrame()
  {
    if (!frames++) LOG("[view] first frame drawn");
    publishFrame();
  }

  void publishFrame()
  {
    if (shown && !published && screen_drawn != frameBaseline && screen_presented() && !video_waiting() && allowed && !changing &&
        lastSource == carplay_source() && carplay_drawable() && carplay_link == LINK_PHONE) {
      published = true;
      set("pictureHeight", FULL_H);
      if (placedMode == SURFACE_FULL) {
        nativeSeen = true;
        cancelled = false;  /* A previous cancellation ended only that link. */
        parked = false;
        LOG("[native] presented 748x856 at %d,%d", last.x, last.y);
      }
    }
  }

  void onFull(bool reconnect = false)
  {
    if (grantPending || entry != IDLE || tilePending || reconnectPending) return;
    LOG("[view] full screen asked for");
    if (sysui && !changing && allowed && (surfaceMode() == SURFACE_TILE || shortWindow()) &&
        carplay_link > 0 && carplay_live != LIVE_PAUSED && !screen_failed() && !video_blocked()) {
      if (!reconnect && !carplay_wanted() && carplay_live == LIVE_NO) {
        beginEntry(false);
        return;
      }
      if (shortWindow() && (!carplay_priority_clear() || !sameLayout(last, sysui->getWidgetAttribute()))) return;
      /* Keep a second tap from cancelling a pending long-press before Will. */
      tilePending = true;
      reconnectPending = reconnect;
      reconnectAt = GetTickCount();
      carplay_manual_full();
      sysui->requestFullScreenView();
    }
  }

  /* command(int what, int value) of main.qml */
  void onCommand(void **a)
  {
    if (!a || !a[1] || !a[2]) return;
    int what = *(int *)a[1], v = *(int *)a[2];
    if ((!sysui || changing || awaitingFull || carplay_live == LIVE_PAUSED || (!beat && !timer)) &&
        !(what == 2 && !v)) return;
    if ((what == 1 || (what == 2 && v) || what == 3) && !sameFull()) return;
    if (what == 5 && v && !reconnectPending && allowed && carplay_link == LINK_PHONE &&
        carplay_wanted() && !screen_failed() && !video_blocked() && carplay_priority_clear()) {
      if (surfaceMode() == SURFACE_TILE && carplay_live == LIVE_YES && published && pictureKey()) {
        /* A long press on the preview asks for a real full-screen grant.
         * Do not restart a stream while another surface owns the display. */
        onFull(true);
      } else if (surfaceMode() == SURFACE_FULL && carplay_live == LIVE_STALE) {
        carplay_reconnect();
      }
      return;
    }
    /* A manual retry from a restored tile follows the same one-shot path. */
    if (what == 4 && v && entry == IDLE && allowed && surfaceMode() == SURFACE_TILE &&
        carplay_link > 0 && carplay_live == LIVE_NO && !carplay_wanted() &&
        !screen_failed() && !video_blocked()) {
      onFull();
      return;
    }
    if (what == 1 || what == 2) {
      cancelEntry();
      cableWait = firstLink = coldOpen = tilePending = reconnectPending = false;
      cancelled = what == 2 && !v;
      grantWill = grantPending = returnNeeded = serviceLost = false;
      detached = false;
      if (what == 2 && !v && nativeSeen && carplay_link > 0 && carplay_live >= LIVE_NO &&
          !screen_failed() && !video_blocked()) {
        /* End this connection, not the next physical attachment. No
         * reconnect for the same phone even if another Did arrives. */
        parked = true;
        detached = carplay_link == LINK_READY;
        carplay_park();
        set(Wanted, 0);
        LOG("[session] cancelled current link");
        return;
      }
      parked = false;
      if (what == 2 && !v) nativeSeen = false;
    }
    if (what == 1) carplay_resize();
    else if (what == 2) {
      bool retryInitial = v && carplay_live < LIVE_NO && !nativeSeen && !carplay_wanted() && sameFull();
      carplay_show(v, retryInitial);
      firstLink = retryInitial && carplay_wanted();
      set(Wanted, carplay_wanted());
    }
    else if (what == 3) carplay_press();
  }

  /* the QML is there: show the window if the unit already gave the app its place */
  void start()
  {
    loaded = root() != 0;
    if (!loaded) return;
    beat = startTimer(10, Qt::CoarseTimer);
    if (!beat) watch();
    if (!sysui) {   /* No reliable ownership signals. Never assume a full-screen layout. */
      changing = true;
      show();
      return;
    }
    watch();
    if (!timer && !beat) {
      /* Neither control nor layout timer registered. Try the normal
       * playback clock once. Its first control tick will restore 10 ms. */
      beat = startTimer(5, Qt::CoarseTimer);
      fastBeat = beat != 0;
    }
    if (coldOpen && (timer || beat)) set("autoWaiting", 1);
    applyLayout(false, true);
    if (!beat && !timer) {
      LOGE("[view] no timers available, waiting for a layout notification");
      set(Link, LINK_CLOSED);
      return;
    }
    if (!changing && coldOpen) enterApplication();
  }

  /* The window covers the whole screen and stays there; the app moves inside it (qml/main.qml). */
  void applyLayout(bool paired = false, bool initial = false)
  {
    if (!sysui || changing) return;
    SystemUI_LayoutInfo l = sysui->getWidgetAttribute();
    /* The launch rectangle and a completed Will/Did pair are the only
     * sources of new full-screen authority. A poll can revoke it, never
     * create it. An unpaired Did must still be acknowledged to the HMI. */
    if (paired || (initial && !confirmed && l.layoutState == 4)) {
      authorized = l;
      confirmed = true;
    } else if (authorized.layoutState == 4 && !sameLayout(l, authorized)) {
      confirmed = false;
      authorized = {};
    }
    bool blocked = l.layoutState == 4 && !(confirmed && sameLayout(l, authorized));
    int now = l.layoutState == 2 ? 1 : 2;
    if (described != now) { described = now; describe(sysui, now == 1); }
    if (blocked != awaitingFull || !sameLayout(l, last) || (loaded && !geometrySent)) {
      awaitingFull = blocked;
      if (shown || quietFull) screen_place(0, 0, 0, 0, 0);
      placedMode = SURFACE_OFF;    /* invalidate the previous frame even if only the bounds changed */
      last = l;
      LOG("[view] layout x=%d y=%d w=%d h=%d free from %d,%d state=%u", l.x, l.y, l.width, l.height, l.secondaryX, l.secondaryY, l.layoutState);
      place(l);
      geometrySent = loaded;
    }
    render(!awaitingFull && (l.layoutState == 3 || l.layoutState == 4));
  }

  void place(const SystemUI_LayoutInfo &l)
  {
    int top = l.layoutState == 3 && l.secondaryY > l.y ? l.secondaryY : l.y;     /* a banner of the unit covers what is above */
    set("safeX", l.x); set("safeY", l.y); set("safeWidth", l.width); set("safeHeight", l.height); set("freeY", top); set("layoutState", (int)l.layoutState);
    show();
  }

  int surfaceMode() const
  {
    if (!sysui) return SURFACE_OFF;
    if (changing || awaitingFull) return SURFACE_MOVING;
    if (last.layoutState == 4 && native_view(last.x, last.y, last.width, last.height)) return SURFACE_FULL;
    if (last.layoutState == 3 && last.width > 0 && last.height > 0 &&
        last.x >= 0 && last.y >= 0 && last.width <= 768 - last.x && last.height <= 1024 - last.y &&
        last.secondaryY < last.y + last.height) return SURFACE_TILE;
    return SURFACE_OFF;
  }

  int pictureKey() const
  {
    return surfaceMode() >= SURFACE_TILE && carplay_drawable() ? FULL_W * 4096 + FULL_H : 0;
  }

  enum { FIRST_ATTACH_MS = 1200 };

  void show()
  {
    int mode = surfaceMode();
    /* Clear the previous layout before carplay_surface samples the
     * first-draw counter. A late completion cannot enable new input. */
    if ((shown || quietFull) && mode != placedMode && placedMode != SURFACE_OFF) screen_place(0, 0, 0, 0, 0);
    // A short window can preserve a first cable wait or an outstanding
    // link grant. Do not preserve an interrupted camera return from it.
    bool partial = shortWindow();
    bool partialReturn = grantPending && !cameraGrant && partial && GetTickCount() - grantAt < 3000;
    bool retain = nativeSeen && (last.layoutState == 2 || mode == SURFACE_TILE || partialReturn ||
                                 (grantPending && cameraGrant && GetTickCount() - grantAt < 3000));
    if (mode == SURFACE_OFF && last.layoutState == 2 && retain) parked = true;
    /* A short-source prompt can be followed by a tile before or after
     * the physical disconnect. Keep only the prepared profile, never a
     * stream or input. The first real attachment still needs a paired
     * full grant. Do not infer a foreground launch from a restored tile. */
    int cable = carplay_link, state = carplay_live;
    bool shortSource = carplay_source() == ((FULL_W << 16) | 480);
    // A tile can arrive just after attachment and before the first frame.
    // Carry that edge once, only from an observed cable wait. Never treat a
    // short source or a hidden app as a new connection.
    bool attaching = (mode == SURFACE_TILE || partial) && cable == LINK_PHONE && cableWait &&
                     GetTickCount() - readyAt < FIRST_ATTACH_MS && !shortSource &&
                     carplay_refresh == REFRESH_OFF && entry == IDLE && !grantPending;
    if (firstLink && !nativeSeen && !cancelled && confirmed && sameLayout(last, authorized) &&
        (mode == SURFACE_TILE || last.layoutState == 2 || partial) && !screen_failed() && !video_blocked() &&
        cable > 0 && (state == LIVE_NO || state == LIVE_ASKED) &&
        (parked || (carplay_wanted() && (cable == LINK_READY || attaching ||
          carplay_refresh >= REFRESH_EMPTY || shortSource)))) {
      if (!parked) LOG("[entry] holding initial cable wait across tile");
      retain = parked = true;
      if (cable == LINK_READY || attaching) detached = true;
      cableWait = false;
    }
    carplay_surface(mode, last.x, last.y, last.width, last.height, retain);
    set("shortGrant", partial ? 1 : 0);
    unsigned shape = carplay_source();
    if (shape != lastSource) {
      lastSource = shape;
      published = false;
      frameBaseline = screen_drawn;
      set("pictureHeight", 0);
      set("sourceWidth", (int)(shape >> 16));
      set("sourceHeight", (int)(shape & 65535));
    }
    int next = pictureKey();
    // Stale means no picture, not a new HMI layout. Keep only the
    // authorized rectangle, with presentation and input revoked. A
    // single new decoder output may arrive before the next GUI tick.
    bool quiet = !next && (shown || quietFull) && mode == SURFACE_FULL &&
                 mode == placedMode && allowed && carplay_live == LIVE_STALE &&
                 carplay_link == LINK_PHONE && carplay_wanted() &&
                 shape == ((FULL_W << 16) | FULL_H) && !screen_failed() && !video_blocked();
    if (next != shown || mode != placedMode) {
      if (!(quietFull && next && mode == SURFACE_FULL)) frameBaseline = screen_drawn;
      published = false;
      placedMode = mode;
    }
    if (quiet && !quietFull) screen_quiet();
    quietFull = quiet;
    shown = next;
    if (shown && mode == SURFACE_TILE) {
      int top = last.secondaryY > last.y ? last.secondaryY : last.y;
      screen_place(last.x, top, last.width, last.y + last.height - top, 1);
    } else if (shown) screen_place(last.x, last.y, last.width, last.height, 0);
    else if (!quietFull) screen_place(0, 0, 0, 0, 0);
    syncVideoLock();
    set(Live, changing || awaitingFull ? LIVE_PAUSED : carplay_live);
    set(Wanted, carplay_wanted());
    set("pictureHeight", shown && published ? carplay_h : 0);
    view->quickWindow()->update();
  }

protected:
  /* right after a change the unit may not have settled the place yet: ask again for six seconds */
  void timerEvent(QTimerEvent *e) override
  {
    int id = e->timerId();
    if (beat && id == beat) {
      if (fastBeat) {
        pictureOnly = !pictureOnly;
        if (pictureOnly) {
          /* A half tick never drives connection or ownership transitions.
           * Only request a repaint for an unchanged, drawable surface. */
          unsigned pictures = video_pictures;
          if (seen != pictures && shown && allowed && !changing && published &&
              lastLive == carplay_live && lastSource == carplay_source() && shown == pictureKey()) {
            seen = pictures;
            activeTicks = 20;
            view->quickWindow()->update();
          }
          return;
        }
      }
      onBeat();
      return;
    }
    if (!timer || id != timer) return;
    if (loaded && !beat) {
      /* Keep the layout watchdog alive until a real control timer exists.
       * Do not interpret a failed registration as a usable timer ID. */
      beat = startTimer(10, Qt::CoarseTimer);
      /* Run control at the watchdog's pace if Qt keeps refusing 10 ms.
       * Keep retrying, and never retire the only active event source. */
      if (!beat) { applyLayout(); onBeat(); return; }
    }
    applyLayout();
    /* shown for two seconds and nothing drawn: the window is hidden and shown again, which brought the first frame of SPAppstore's early versions */
    if (!changing && carplay_live != LIVE_PAUSED && !screen_recovering() && allowed && !frames && ++blank % 8 == 0) {
      LOG("[view] no frame drawn yet: the window is shown again");
      view->window()->hide();
      view->window()->show();
      if (blank < 40) ticks = 24;
    }
    if (--ticks <= 0 && timer) { killTimer(timer); timer = 0; LOG("[view] settled: state %u, %u frames drawn", last.layoutState, frames); }
  }

private:
  static bool sameLayout(const SystemUI_LayoutInfo &a, const SystemUI_LayoutInfo &b)
  {
    /* Only a tile uses the secondary banner. A full-screen poll can
     * report zero for both unused coordinates while the original
     * primary rectangle and its paired grant are unchanged. */
    return a.layoutState == b.layoutState && a.x == b.x && a.y == b.y &&
           a.width == b.width && a.height == b.height &&
           (a.layoutState == 4 || (a.secondaryX == b.secondaryX && a.secondaryY == b.secondaryY));
  }

  bool shortWindow() const
  {
    /* Some launches are labelled full while still reporting a half-height
     * rectangle. This is an invitation to request a real layout only. */
    return confirmed && !changing && !awaitingFull && last.layoutState == 4 &&
           last.width == FULL_W && last.height == 480 && last.x >= 0 && last.y >= 0 &&
           last.x <= 768 - FULL_W && last.y <= 1024 - 480 && sameLayout(last, authorized);
  }

  bool reconnectValid() const
  {
    return carplay_link == LINK_PHONE && carplay_live == LIVE_YES && carplay_wanted() &&
           allowed && !screen_failed() && !video_blocked() && GetTickCount() - reconnectAt < 3000;
  }

  bool sameFull() const
  {
    return confirmed && allowed && surfaceMode() == SURFACE_FULL && sameLayout(last, authorized);
  }

  /* An icon launch is a foreground event. A restored tile or a poll is
   * not. The OEM owns the layout; the receiver owns link negotiation.
   * A link edge cannot consume, revoke or fabricate a layout grant. */
  enum Entry { IDLE, VISIBLE, REQUESTED, AUTHORIZED };

  void cancelEntry()
  {
    if (entry != IDLE) LOG("[native] pending preparation cancelled");
    entry = IDLE;
    entryWill = false;
    set("autoWaiting", 0);
  }

  void enterApplication()
  {
    if (!loaded || !sysui || changing || !allowed || (surfaceMode() < SURFACE_TILE && !shortWindow())) {
      set("autoWaiting", 0);
      return;
    }
    /* The initial layout is supplied by the HMI at launch. In particular
     * it may already be full. Never replace it with a later layout poll. */
    if (!confirmed) { confirmed = true; authorized = last; }
    coldOpen = false;
    beginEntry(true);
  }

  void beginEntry(bool automatic)
  {
    if (entry != IDLE || grantPending || returnNeeded || carplay_wanted()) return;
    if (firstLink && parked && !nativeSeen) detached = false;
    automaticEntry = automatic;
    cancelled = false;
    entry = sameFull() ? AUTHORIZED : VISIBLE;
    set("autoWaiting", 1);
    if (automatic) LOG("[entry] foreground open, waiting for CarPlay");
    driveEntry();
  }

  void driveEntry()
  {
    if (entry == IDLE || (!beat && !timer)) return;
    int link = carplay_link, live = carplay_live;
    if (!sysui || !loaded || link < LINK_NONE || live < LIVE_NO || video_blocked() || screen_failed() ||
        (!automaticEntry && live == LIVE_PAUSED) ||
        (entry == REQUESTED && GetTickCount() - prepareAt >= 3000)) {
      cancelEntry();
      return;
    }
    if (changing || entry == REQUESTED) return;
    if (!allowed || (surfaceMode() < SURFACE_TILE && !shortWindow()) || (entry == AUTHORIZED && !sameFull())) {
      cancelEntry();
      return;
    }
    if (live != LIVE_NO || link == LINK_NONE || !carplay_entry_clear()) return;
    if (carplay_wanted() || grantPending || returnNeeded || !sameLayout(last, sysui->getWidgetAttribute())) {
      cancelEntry();
      return;
    }
    if (entry == VISIBLE) {
      if ((surfaceMode() != SURFACE_TILE && !shortWindow()) || (automaticEntry && !sameLayout(last, authorized))) {
        cancelEntry();
        return;
      }
      carplay_manual_full();
      entry = REQUESTED;
      prepareAt = GetTickCount();
      entryWill = false;
      LOG("[native] prepare requested on tile, awaiting full grant");
      sysui->requestFullScreenView();
      return;
    }
    /* Only a confirmed, native full viewport may open this session.
     * Publish intent before clearing the wait panel to avoid a flash. */
    if (!carplay_enter()) return;
    parked = false;
    firstLink = !nativeSeen;
    cableWait = firstLink && link == LINK_READY;
    readyAt = GetTickCount();
    entry = IDLE;
    set(Link, link);
    set(Wanted, 1);
    set("autoWaiting", 0);
    LOG("[entry] full view ready, phone=%d", link == LINK_PHONE);
  }

  void startAgain()
  {
    parked = false;
    carplay_resize();
    if (carplay_link == LINK_READY) carplay_show(1, 0); /* service came back before attachment */
    else carplay_granted(0);
    set(Wanted, carplay_wanted());
  }

  /* GUI-thread only. Remember either a presented native session or the
   * first foreground cable wait. Never infer a grant from layout polling.
   * A closed service is distinct from an unreadable or unknown one. */
  void observeLink()
  {
    if (grantPending && (GetTickCount() - grantAt >= 3000 || carplay_live == LIVE_PAUSED ||
                         (cameraGrant && !carplay_priority_clear()) ||
                         carplay_link != LINK_PHONE || video_blocked() || screen_failed())) {
      grantPending = grantWill = false;
      if (!cameraGrant) set("autoWaiting", 0);
      if (cameraGrant) LOG("[session] camera return cancelled by timeout or interruption");
      else LOG("[session] link return expired or interrupted");
    }
    if (!firstLink || nativeSeen || parked || cancelled || carplay_link <= LINK_NONE ||
        carplay_live == LIVE_PAUSED || !carplay_wanted()) cableWait = false;
    else if (carplay_link == LINK_READY) {
      cableWait = true;
      readyAt = GetTickCount();
    } else if (cableWait && GetTickCount() - readyAt >= FIRST_ATTACH_MS) cableWait = false;
    bool initialWait = firstLink && parked && !cancelled;
    if (!sysui || (!nativeSeen && !initialWait)) return;
    int link = carplay_link;
    if (initialWait && (link <= LINK_NONE || carplay_live == LIVE_PAUSED)) {
      firstLink = detached = returnNeeded = grantPending = parked = false;
      return;
    }
    if (screen_failed() || video_blocked() || link < LINK_NONE || carplay_live < LIVE_NO) {
      if (carplay_live == LIVE_STALE && link > 0 && !screen_failed() && !video_blocked()) return;
      nativeSeen = detached = returnNeeded = grantPending = serviceLost = parked = false;
      return;
    }
    if (link == LINK_NONE) {
      if (!parked && sameFull()) serviceLost = true;
      grantPending = returnNeeded = false;
      return;
    }
    if (serviceLost && sameFull() && carplay_priority_clear()) {
      serviceLost = detached = false;
      LOG("[session] projection service returned, preparing native view");
      startAgain();
      return;
    }
    if (link == LINK_READY) {
      if (!detached) {
        detached = true;
        grantPending = returnNeeded = false;
        if (!changing && (surfaceMode() == SURFACE_TILE || last.layoutState == 2)) {
          parked = true;
          carplay_park();
        }
      }
      return;
    }
    if (link != LINK_PHONE) return;
    // A pending manual entry already owns this attachment. Do not let
    // the link poll create a second request or cancel the user's tap.
    if (entry != IDLE) {
      detached = returnNeeded = false;
      return;
    }
    if (detached) {
      detached = false;
      if (parked || surfaceMode() == SURFACE_TILE) returnNeeded = true;
    }
    if (initialWait && returnNeeded && !changing && !carplay_priority_clear() && carplay_entry_clear()) {
      /* The media page actually owns the display. Leave a working
       * manual action instead of a pending request that blocks taps. */
      returnNeeded = false;
      return;
    }
    if (!returnNeeded || grantPending || changing || !confirmed || !sameLayout(last, authorized) ||
        !carplay_priority_clear() || carplay_live != LIVE_NO || !loaded) return;
    if (!(sameFull() || (allowed && (surfaceMode() == SURFACE_TILE || (initialWait && shortWindow()))) ||
          last.layoutState == 2)) return;
    returnNeeded = false;
    if (initialWait && sameFull() && sameLayout(last, sysui->getWidgetAttribute())) {
      LOG("[session] initial link on confirmed full view");
      startAgain();
      return;
    }
    cameraGrant = false;
    set("autoWaiting", 1);
    grantPending = true;
    grantWill = false;
    grantAt = GetTickCount();
    carplay_park();
    LOG("[session] new link, requesting one full-screen grant");
    sysui->requestFullScreenView();
  }

  /* The notification can be lost during an unplug. A timeout alone is not
   * permission to draw. The last confirmed surface must still be assigned
   * on three consecutive probes, all while the system UI is clear. */
  void recheckLayout()
  {
    if (!mayRecheck || !sysui || !changing || !allowed || GetTickCount() - changeAt < 2500) return;
    if (carplay_live == LIVE_PAUSED || !carplay_priority_clear()) { stableReads = 0; return; }
    SystemUI_LayoutInfo current = sysui->getWidgetAttribute();
    if (!sameLayout(current, authorized)) {
      mayRecheck = false;
      LOG("[view] awaiting confirmation for changed layout");
      return;
    }
    if (++stableReads < 3) return;
    mayRecheck = false;
    changing = false;
    LOG("[view] previous layout revalidated after missing notification");
    show();   /* A real Did, even if late, is the only reason to acknowledge. */
    watch();
  }

  /* Keep the 10 ms control and 200 ms status periods. During moving video
   * insert a cheap picture check halfway between control ticks. One timer
   * only, reverting on hide, layout loss or 200 ms without new pictures. */
  void playbackRate(bool fast)
  {
    if (rateLimited) {
      if (GetTickCount() - rateFailure < 1000) return;
      rateLimited = false;
    }
    if (fast == fastBeat) return;
    int replacement = startTimer(fast ? 5 : 10, Qt::CoarseTimer);
    if (!replacement) {
      /* Keep the working timer. A resource shortage must not cause an
       * allocation attempt on every control tick. Use wrap-safe elapsed time. */
      rateFailure = GetTickCount();
      rateLimited = true;
      return;
    }
    if (beat) killTimer(beat);
    beat = replacement;
    fastBeat = fast;
    pictureOnly = false;
  }

  void syncVideoLock()
  {
    // A deadline blocks input until the original reader returns. A
    // permanent failure has precedence over the transient waiting state.
    int state = (screen_failed() || video_blocked()) ? 1 : screen_timed_out() ? 2 : 0;
    if (state == 2 && sent[Locked] != 2) LOG("[screen] waiting for GPU completion after deadline");
    if (!state && sent[Locked] == 2) LOG("[screen] GPU wait ended, awaiting confirmed picture");
    set(Locked, state);
  }

  void onBeat()
  {
    syncVideoLock();
    observeLink();
    if (firstLink && (screen_failed() || video_blocked() || carplay_link < LINK_NONE ||
                      carplay_live < LIVE_NO || nativeSeen)) firstLink = false;
    if (firstLink && carplay_link == LINK_NONE && !changing && sameFull() && entry == IDLE) {
      firstLink = false;
      automaticEntry = true;
      entry = AUTHORIZED;
      set("autoWaiting", 1);
      LOG("[entry] receiver lost before first frame, waiting for service");
    }
    driveEntry();
    int refresh = carplay_refresh;
    if (refresh != lastRefresh) { lastRefresh = refresh; set("refreshState", refresh); }
    if (tilePending && (GetTickCount() - reconnectAt >= 3000 || carplay_link <= LINK_NONE ||
                        screen_failed() || video_blocked())) tilePending = false;
    if (reconnectPending && !reconnectValid()) {
      tilePending = false;
      reconnectPending = false;
      LOG("[view] pending reconnect cancelled");
    }
    /* show() already schedules a redraw. Use a single generation snapshot
     * so a picture arriving during show() is still visible on the next tick. */
    unsigned pictures = video_pictures;
    int live = carplay_live;
    bool changed = live != lastLive;
    if (changed) { lastLive = live; set(Link, carplay_link); }
    bool redraw = changed || lastSource != carplay_source() || shown != pictureKey();
    if (redraw) show();
    // A failed EGL lookup can consume the sole Qt notification of a
    // static page. Coalesce retries with live frames and layout changes.
    if (published && (!screen_presented() || video_waiting())) {
      published = false;
      set("pictureHeight", 0);
    }
    unsigned repaints = video_repaints;
    if (shown && allowed && !changing && (seenRepaints != repaints || screen_retry_due(video_queued_at, pictures))) {
      seenRepaints = repaints;
      if (!redraw) view->quickWindow()->update();
      redraw = true;
    }
    if (shown && allowed && seen != pictures) {
      seen = pictures;
      activeTicks = 20;
      if (!redraw) view->quickWindow()->update();
    } else if (activeTicks) activeTicks--;
    publishFrame();
    if (!shown || !allowed || changing) activeTicks = 0;
    playbackRate(activeTicks && published);
    if (beat && beats++ % 20) return;
    recheckLayout();
    set(Wanted, carplay_wanted());
    int mode = surfaceMode();
    if (sysui && allowed && confirmed && !changing && !grantPending && !returnNeeded &&
        entry == IDLE && !reconnectPending && !tilePending && !cancelled &&
        sameLayout(last, authorized) && carplay_resume_camera(mode)) {
      if (!sameLayout(sysui->getWidgetAttribute(), authorized) || !carplay_priority_clear()) {
        carplay_manual_full();
        LOG("[session] camera return cancelled by layout or priority");
        return;
      }
      if (mode == SURFACE_FULL && sameFull()) {
        LOG("[session] camera returned directly to authorized full view");
        parked = false;
        carplay_granted(1);
        set(Wanted, carplay_wanted());
        return;
      }
      if (mode != SURFACE_TILE) return;
      set(Wanted, 0);
      cameraGrant = grantPending = true;
      grantWill = false;
      grantAt = GetTickCount();
      LOG("[view] camera released, requesting previous full view once");
      sysui->requestFullScreenView();
    }
    set(Link, carplay_link); set(Size, carplay_size); set(Live, changing || awaitingFull ? LIVE_PAUSED : carplay_live);
  }

  void watch()
  {
    ticks = 24;
    if (!timer) timer = startTimer(250, Qt::CoarseTimer);
  }

  void render(bool on)
  {
    if (on == allowed || (on && !loaded)) return;
    allowed = on;
    LOG("[view] window %s", on ? "shown" : "hidden");
    if (!on) { view->window()->hide(); return; }
    view->window()->show();
    /* Leave focus arbitration to the car. */
  }

  QIVIBuiltInSystemUI *sysui;
  int timer, ticks;
  bool changing, allowed, loaded;
  bool geometrySent = false, tilePending = false, awaitingFull = false;
  unsigned frames, blank;
  int beat;                                            /* the timer of onBeat */
  bool fastBeat = false, pictureOnly = false, rateLimited = false;
  unsigned activeTicks = 0, rateFailure = 0;
  int described;                                       /* the tile: 0 to be given, 1 name and picture, 2 empty */
  unsigned beats, seen;
  unsigned seenRepaints = 0;
  int shown;                                           /* the size of the picture that is on the screen, 0: none */
  int lastLive = -99, lastRefresh = -1, placedMode = SURFACE_OFF;
  unsigned frameBaseline = 0, lastSource = 0, prepareAt = 0;
  Entry entry = IDLE;
  bool automaticEntry = false, entryWill = false, coldOpen = false, unfolding = false;
  bool cancelled = false, firstLink = false, cableWait = false;
  unsigned readyAt = 0;
  bool published = false, quietFull = false;
  bool confirmed = false, mayRecheck = false, reconnectPending = false;
  bool nativeSeen = false, parked = false, detached = false, serviceLost = false;
  bool grantPending = false, grantWill = false, returnNeeded = false, cameraGrant = false;
  unsigned grantAt = 0;
  unsigned changeAt = 0, stableReads = 0, reconnectAt = 0;
  SystemUI_LayoutInfo authorized = {};
  SystemUI_LayoutInfo last;
};

static void shell_static_metacall(QObject *o, QMetaObject::Call c, int id, void **a)
{
  ViewShell *s = static_cast<ViewShell *>(o);
  if (c != QMetaObject::InvokeMetaMethod) return;
  if (id == 0) s->onWill();
  else if (id == 1) s->onDid();
  else if (id == 2) s->onFrame();
  else if (id == 3) s->onFull();
  else if (id == 4) s->onCommand(a);
  else if (id == 5) screen_draw();                     /* on Qt's drawing thread: touches nothing of the object */
}

static bool link_signal(QObject *sender, const char *signal, QObject *receiver, const char *slot, const char *what, Qt::ConnectionType how = Qt::AutoConnection)
{
  /* "2" and "1" are what Qt's SIGNAL() and SLOT() macros put in front */
  QMetaObject::Connection c = QObject::connect(sender, signal, receiver, slot, how);
  LOG("[view] connect %s: %s", what, c.d_ptr ? "ok" : "FAILED");
  return c.d_ptr != 0;
}

/* ---- IVIExtension.dll, loaded while running ------------------------------------------ */

struct LateImport { void **slot; const char *name; };
extern "C" LateImport late_IVIExtension[];                /* made by ihu/toolchain.py from qt.imports */

static bool load_ivi()
{
  HANDLE m = LoadLibraryW(L"IVIExtension.dll");
  if (!m) { LOG("[view] IVIExtension.dll cannot be loaded, error %u", GetLastError()); return false; }
  for (LateImport *f = late_IVIExtension; f->slot; f++) {
    wchar_t w[200];
    int i = 0;
    for (; f->name[i] && i < 199; i++) w[i] = (wchar_t)f->name[i];
    w[i] = 0;
    *f->slot = GetProcAddressW(m, w);
    if (!*f->slot) { LOG("[view] IVIExtension.dll has no %s", f->name); return false; }
  }
  register_app = (register_fn)GetProcAddressW(m, L"?registerAppDescriptions@QIVIBuiltInSystemUI@@QAAXVQString@@00W4SliderType@1@III_N@Z");
  if (!register_app) LOG("[view] IVIExtension.dll cannot register a name for the tile");
  wsprintfW(tile_picture, L"%sapp\\tile_icon.png", g_base);
  LOG("[view] IVIExtension.dll loaded");
  return true;
}

/* ---- setting it up ------------------------------------------------------------------- */

ViewShell *shell_start(QQuickView *view)
{
  QIVIBuiltInSystemUI *sysui = 0;
  if (load_ivi()) {
    void *uiMemory = ihu_alloc(1024);
    if (!uiMemory) return 0;
    sysui = new (uiMemory) QIVIBuiltInSystemUI();
  }
  shell_meta.d.superdata = qobject_meta_import;
  void *shellMemory = ihu_alloc(sizeof(ViewShell) + 64);
  if (!shellMemory) return 0;
  ViewShell *shell = new (shellMemory) ViewShell(view, sysui);
  link_signal(view->object(), "2frameSwapped()", shell, "1onFrame()", "frameSwapped");
  if (screen_start() && !link_signal(view->object(), "2afterRendering()", shell, "1onDraw()", "afterRendering", Qt::DirectConnection)) {
    screen_fail();
    LOGE("[screen] afterRendering connection failed");
  }
  if (sysui) {
    link_signal(sysui->object(), "2notifyWillSetWidgetState()", shell, "1onWill()", "notifyWillSetWidgetState");
    link_signal(sysui->object(), "2notifyDidSetWidgetState()", shell, "1onDid()", "notifyDidSetWidgetState");
    SystemUI_StartUpInfo st = sysui->requestGetStartUpInformation();
    shell->startup(st.isResume != 0);
    LOG("[view] start-up info: resume=%u category=%u audio=%u", st.isResume, st.appCategory, st.audioPriority);
    sysui->requestSwitchImageOperationOnTile(true);
  }
  return shell;
}

void shell_qml_loaded(ViewShell *shell)
{
  QObject *root = reinterpret_cast<QObject *>(shell->view->rootObject());
  if (root) {
    link_signal(root, "2fullScreenAsked()", shell, "1onFull()", "fullScreenAsked");
    link_signal(root, "2command(int,int)", shell, "1onCommand()", "command");
  }
  else LOG("[view] the QML did not load");
  shell->start();
}
