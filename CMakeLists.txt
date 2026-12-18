target_include_directories(app PRIVATE include)
target_sources(app PRIVATE src/behaviors/behavior_romaji_guard.c)

if(CONFIG_ZMK_ROMAJI_GUARD)
  target_include_directories(app PRIVATE src/romaji_guard)
  target_sources(app PRIVATE
    src/romaji_guard/romaji_guard.c
    src/romaji_guard/rg_policy.c
    src/romaji_guard/rg_hmm.c
    src/romaji_guard/rg_model_data.c
    src/romaji_guard/rg_dict_data.c
  )
endif()
