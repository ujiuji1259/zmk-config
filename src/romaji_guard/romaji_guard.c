/*
 * romaji-guard: 打鍵列から英語かローマ字 (日本語) かを判定し、IME のかな / 英数を自動で切り替える。
 *
 * keycode_state_changed を hid_listener の手前で預かり (capture)、rg_policy が判定の確定した順に
 * 流す (release)。モードを変える必要があれば、その手前にかな (LANG1) / 英数 (LANG2) を差し込む。
 * BS で打ち直すことはしない。
 */

#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>

#include <dt-bindings/zmk/hid_usage.h>
#include <dt-bindings/zmk/hid_usage_pages.h>
#include <dt-bindings/zmk/keys.h>
#include <dt-bindings/zmk/modifiers.h>
#include <zmk/event_manager.h>
#include <zmk/events/keycode_state_changed.h>
#include <zmk/keys.h>

#include "rg_model.h"
#include "rg_policy.h"
#include "romaji_guard.h"

LOG_MODULE_REGISTER(romaji_guard, CONFIG_ZMK_LOG_LEVEL);

#define MODS_SHIFT (MOD_LSFT | MOD_RSFT)
#define MODS_SHORTCUT (MOD_LCTL | MOD_RCTL | MOD_LALT | MOD_RALT | MOD_LGUI | MOD_RGUI)

/* rg_policy に預けた順に、実際のイベントのコピーを持つ */
static struct zmk_keycode_state_changed_event held[RG_QUEUE_LEN];
static uint8_t held_head, held_len;
/* held[i] の押下に紐付けた離上。押下を流したらすぐ続けて流す */
static struct zmk_keycode_state_changed_event released[RG_QUEUE_LEN];
static bool has_release[RG_QUEUE_LEN];

static struct rg_policy policy;
static bool enabled = IS_ENABLED(CONFIG_ZMK_ROMAJI_GUARD_ENABLED_AT_BOOT);
static bool order_ok;   /* hid_listener より前で呼ばれているか (起動時に確認) */
static bool busy;       /* rg_policy の処理中。流したイベントから派生したイベントは素通しする */
static bool injecting;  /* 自分で差し込んだかな / 英数キー */
static uint8_t mods;    /* 見えている修飾キーの状態 (預かり中の修飾キーも含める) */
static int64_t last_press;

static struct k_work_delayable hold_timeout_work;

static void tap(uint32_t encoded) {
    int64_t now = k_uptime_get();
    injecting = true;
    raise_zmk_keycode_state_changed_from_encoded(encoded, true, now);
    raise_zmk_keycode_state_changed_from_encoded(encoded, false, now);
    injecting = false;
}

static void on_emit(void *ctx, enum rg_op op) {
    ARG_UNUSED(ctx);
    switch (op) {
    case RG_OP_PASS: {
        if (held_len == 0) {
            LOG_ERR("nothing to release");
            return;
        }
        uint8_t i = held_head;
        struct zmk_keycode_state_changed_event ev = held[i];
        bool rel = has_release[i];
        has_release[i] = false;
        held_head = (held_head + 1) % RG_QUEUE_LEN;
        held_len--;
        ZMK_EVENT_RELEASE(ev);
        if (rel) {
            ZMK_EVENT_RELEASE(released[i]);
        }
        break;
    }
    case RG_OP_TAP_KANA:
        tap(LANG1);
        break;
    case RG_OP_TAP_EISU:
        tap(LANG2);
        break;
    }
}

static void schedule_timeout(void) {
    if (rg_policy_holding(&policy)) {
        k_work_reschedule(&hold_timeout_work, K_MSEC(CONFIG_ZMK_ROMAJI_GUARD_HOLD_TIMEOUT_MS));
    } else {
        k_work_cancel_delayable(&hold_timeout_work);
    }
}

static void hold_timeout(struct k_work *work) {
    ARG_UNUSED(work);
    busy = true;
    rg_policy_break(&policy);
    busy = false;
}

static bool is_boundary_key(uint32_t kc) {
    switch (kc) {
    case HID_USAGE_KEY_KEYBOARD_RETURN_ENTER:
    case HID_USAGE_KEY_KEYPAD_ENTER:
    case HID_USAGE_KEY_KEYBOARD_TAB:
    case HID_USAGE_KEY_KEYBOARD_ESCAPE:
    case HID_USAGE_KEY_KEYBOARD_RIGHTARROW:
    case HID_USAGE_KEY_KEYBOARD_LEFTARROW:
    case HID_USAGE_KEY_KEYBOARD_DOWNARROW:
    case HID_USAGE_KEY_KEYBOARD_UPARROW:
    case HID_USAGE_KEY_KEYBOARD_HOME:
    case HID_USAGE_KEY_KEYBOARD_END:
    case HID_USAGE_KEY_KEYBOARD_PAGEUP:
    case HID_USAGE_KEY_KEYBOARD_PAGEDOWN:
        return true;
    default:
        return false;
    }
}

/* 押下をまだ預かっていて、離上がまだ紐付いていないキーの位置 (無ければ -1) */
static int find_held_press(const struct zmk_keycode_state_changed *ev) {
    for (uint8_t k = 0; k < held_len; k++) {
        uint8_t i = (held_head + k) % RG_QUEUE_LEN;
        const struct zmk_keycode_state_changed *h = &held[i].data;
        if (h->state && !has_release[i] && h->usage_page == ev->usage_page &&
            h->keycode == ev->keycode) {
            return i;
        }
    }
    return -1;
}

static enum rg_ev_kind classify(const struct zmk_keycode_state_changed *ev, uint8_t *sym,
                                bool *upper) {
    if (ev->usage_page != HID_USAGE_KEY) {
        return RG_EV_PASSIVE;
    }
    if (is_mod(ev->usage_page, ev->keycode)) {
        uint8_t bit = BIT(ev->keycode - HID_USAGE_KEY_KEYBOARD_LEFTCONTROL);
        mods = ev->state ? (mods | bit) : (mods & ~bit);
        return RG_EV_PASSIVE;
    }
    if (!ev->state) {
        return RG_EV_PASSIVE;
    }

    uint8_t m = mods | ev->implicit_modifiers | ev->explicit_modifiers;
    uint32_t kc = ev->keycode;
    if (m & MODS_SHORTCUT) {
        return RG_EV_BOUNDARY;
    }
    if (kc >= HID_USAGE_KEY_KEYBOARD_A && kc <= HID_USAGE_KEY_KEYBOARD_Z) {
        *sym = (uint8_t)(kc - HID_USAGE_KEY_KEYBOARD_A + 1);
        *upper = (m & MODS_SHIFT) != 0;
        return RG_EV_ALPHA;
    }
    if (kc == HID_USAGE_KEY_KEYBOARD_MINUS_AND_UNDERSCORE && !(m & MODS_SHIFT)) {
        *sym = RG_SYM_DASH;
        return RG_EV_ALPHA;
    }
    if (kc == HID_USAGE_KEY_KEYBOARD_LANG1) {
        return RG_EV_LANG_KANA;
    }
    if (kc == HID_USAGE_KEY_KEYBOARD_LANG2) {
        return RG_EV_LANG_EISU;
    }
    return is_boundary_key(kc) ? RG_EV_BOUNDARY : RG_EV_DELIM;
}

static int romaji_guard_listener(const zmk_event_t *eh) {
    struct zmk_keycode_state_changed *ev = as_zmk_keycode_state_changed(eh);
    if (ev == NULL || injecting || busy || !enabled || !order_ok) {
        return ZMK_EV_EVENT_BUBBLE;
    }

    uint8_t sym = 0;
    bool upper = false;
    enum rg_ev_kind kind = classify(ev, &sym, &upper);

    if (!ev->state && !is_mod(ev->usage_page, ev->keycode)) {
        /* 離上は判定待ちの後ろに並べない。並べると押下だけ先に流れ、ホストからは押しっぱなしに
         * 見えてキーリピートが起きる (hoge と打つと h が連打される)。押下をもう流したキーなら
         * そのまま通し、まだ預かっているなら押下に紐付けて、押下を流した直後に流す。
         * 修飾キーの離上は前後の打鍵との順序に意味があるので、ほかと同じく列に並べる */
        int i = find_held_press(ev);
        if (i < 0) {
            return ZMK_EV_EVENT_BUBBLE;
        }
        released[i] = copy_raised_zmk_keycode_state_changed(ev);
        has_release[i] = true;
        return ZMK_EV_EVENT_CAPTURED;
    }
    if (!rg_policy_has_room(&policy)) {
        return ZMK_EV_EVENT_BUBBLE;
    }

    busy = true;
    if (kind == RG_EV_ALPHA) {
        /* しばらく打鍵がなければ、フォーカスが移ったかもしれないので文脈を切る */
        if (ev->timestamp - last_press > CONFIG_ZMK_ROMAJI_GUARD_IDLE_MS) {
            rg_policy_break(&policy);
        }
        last_press = ev->timestamp;
    }

    struct zmk_keycode_state_changed_event copy = copy_raised_zmk_keycode_state_changed(ev);
    if (kind == RG_EV_ALPHA && upper) {
        /* 判定待ちの間に Shift が離されても大文字のまま流れるようにする */
        copy.data.implicit_modifiers |= MOD_LSFT;
    }
    held[(held_head + held_len) % RG_QUEUE_LEN] = copy;
    held_len++;

    rg_policy_event(&policy, kind, sym, upper);
    busy = false;

    schedule_timeout();
    return ZMK_EV_EVENT_CAPTURED;
}

ZMK_LISTENER(romaji_guard, romaji_guard_listener);
ZMK_SUBSCRIPTION(romaji_guard, zmk_keycode_state_changed);

#if IS_ENABLED(CONFIG_SETTINGS)
/* オン/オフは電源を切っても残す。連打でフラッシュを書き潰さないよう、まとめて保存する */
static void save_enabled(struct k_work *work) {
    ARG_UNUSED(work);
    int err = settings_save_one("romaji_guard/enabled", &enabled, sizeof(enabled));
    if (err < 0) {
        LOG_ERR("failed to save romaji-guard state (%d)", err);
    }
}

static K_WORK_DELAYABLE_DEFINE(save_work, save_enabled);

static int settings_set(const char *name, size_t len, settings_read_cb read_cb, void *cb_arg) {
    if (settings_name_steq(name, "enabled", NULL) && len == sizeof(enabled)) {
        int err = read_cb(cb_arg, &enabled, sizeof(enabled));
        return err < 0 ? err : 0;
    }
    return -ENOENT;
}

SETTINGS_STATIC_HANDLER_DEFINE(romaji_guard, "romaji_guard", NULL, settings_set, NULL, NULL);
#endif

void romaji_guard_set_enabled(bool on) {
    if (on == enabled) {
        return;
    }
    if (!on) {
        busy = true;
        rg_policy_break(&policy);
        busy = false;
        k_work_cancel_delayable(&hold_timeout_work);
    }
    rg_policy_forget_mode(&policy);
    enabled = on;
#if IS_ENABLED(CONFIG_SETTINGS)
    k_work_reschedule(&save_work, K_MSEC(CONFIG_ZMK_SETTINGS_SAVE_DEBOUNCE));
#endif
    LOG_INF("romaji-guard %s", on ? "enabled" : "disabled");
}

bool romaji_guard_is_enabled(void) { return enabled; }

extern struct zmk_event_subscription __event_subscriptions_start[];
extern struct zmk_event_subscription __event_subscriptions_end[];
extern const struct zmk_listener zmk_listener_hid_listener;

static int romaji_guard_init(void) {
    rg_policy_init(&policy, CONFIG_ZMK_ROMAJI_GUARD_MAX_LAG, CONFIG_ZMK_ROMAJI_GUARD_MARGIN,
                   on_emit, NULL);
    k_work_init_delayable(&hold_timeout_work, hold_timeout);

    /* listener はリンク順に呼ばれる。hid_listener より後ろだと預かる前に送信されてしまう */
    int self = -1, hid = -1;
    for (struct zmk_event_subscription *s = __event_subscriptions_start;
         s < __event_subscriptions_end; s++) {
        if (s->event_type != &zmk_event_zmk_keycode_state_changed) {
            continue;
        }
        int idx = s - __event_subscriptions_start;
        if (s->listener == &zmk_listener_romaji_guard) {
            self = idx;
        } else if (s->listener == &zmk_listener_hid_listener) {
            hid = idx;
        }
    }
    order_ok = self >= 0 && (hid < 0 || self < hid);
    if (!order_ok) {
        LOG_ERR("romaji-guard listener (%d) runs after hid_listener (%d); disabled", self, hid);
    }
    return 0;
}

SYS_INIT(romaji_guard_init, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);
