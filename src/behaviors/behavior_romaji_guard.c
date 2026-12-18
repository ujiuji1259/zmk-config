/*
 * &rg RG_OFF / RG_ON / RG_TOG: romaji-guard (かな/英数の自動切り替え) をオン/オフする。
 * コードを書くときやパスワード入力など、判定させたくない場面で切る。状態は電源を切っても残る。
 * CONFIG_ZMK_ROMAJI_GUARD が無効なビルドでは何もしない (同じキーマップを両方のビルドで使うため)。
 */

#define DT_DRV_COMPAT zmk_behavior_romaji_guard

#include <zephyr/device.h>
#include <drivers/behavior.h>
#include <zephyr/logging/log.h>

#include <dt-bindings/zmk/romaji_guard.h>
#include <zmk/behavior.h>

#if IS_ENABLED(CONFIG_ZMK_ROMAJI_GUARD)
#include "../romaji_guard/romaji_guard.h"
#endif

LOG_MODULE_DECLARE(zmk, CONFIG_ZMK_LOG_LEVEL);

#if DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT)

#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)

static const struct behavior_parameter_value_metadata param_values[] = {
    {.display_name = "Off", .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE, .value = RG_OFF},
    {.display_name = "On", .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE, .value = RG_ON},
    {.display_name = "Toggle", .type = BEHAVIOR_PARAMETER_VALUE_TYPE_VALUE, .value = RG_TOG},
};

static const struct behavior_parameter_metadata_set param_metadata_set[] = {{
    .param1_values = param_values,
    .param1_values_len = ARRAY_SIZE(param_values),
}};

static const struct behavior_parameter_metadata metadata = {
    .sets_len = ARRAY_SIZE(param_metadata_set),
    .sets = param_metadata_set,
};

#endif

static int on_keymap_binding_pressed(struct zmk_behavior_binding *binding,
                                     struct zmk_behavior_binding_event event) {
#if IS_ENABLED(CONFIG_ZMK_ROMAJI_GUARD)
    switch (binding->param1) {
    case RG_OFF:
        romaji_guard_set_enabled(false);
        break;
    case RG_ON:
        romaji_guard_set_enabled(true);
        break;
    case RG_TOG:
        romaji_guard_set_enabled(!romaji_guard_is_enabled());
        break;
    default:
        LOG_ERR("unknown romaji-guard command %d", binding->param1);
        return -ENOTSUP;
    }
#endif
    return ZMK_BEHAVIOR_OPAQUE;
}

static int on_keymap_binding_released(struct zmk_behavior_binding *binding,
                                      struct zmk_behavior_binding_event event) {
    return ZMK_BEHAVIOR_OPAQUE;
}

static const struct behavior_driver_api behavior_romaji_guard_driver_api = {
    .binding_pressed = on_keymap_binding_pressed,
    .binding_released = on_keymap_binding_released,
#if IS_ENABLED(CONFIG_ZMK_BEHAVIOR_METADATA)
    .parameter_metadata = &metadata,
#endif
};

BEHAVIOR_DT_INST_DEFINE(0, NULL, NULL, NULL, NULL, POST_KERNEL,
                        CONFIG_KERNEL_INIT_PRIORITY_DEFAULT, &behavior_romaji_guard_driver_api);

#endif /* DT_HAS_COMPAT_STATUS_OKAY(DT_DRV_COMPAT) */
