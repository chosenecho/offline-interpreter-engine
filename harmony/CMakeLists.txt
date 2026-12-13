add_library(offline_ai_napi SHARED
    sdk/src/main/cpp/napi_bridge.cpp
)
set_target_properties(offline_ai_napi PROPERTIES LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}")
target_compile_options(offline_ai_napi PRIVATE -fvisibility=hidden)
target_link_options(offline_ai_napi PRIVATE -Wl,--gc-sections -Wl,--exclude-libs,ALL)
target_include_directories(offline_ai_napi PRIVATE "${CMAKE_CURRENT_LIST_DIR}/sdk/src/main/cpp")
target_link_libraries(offline_ai_napi PRIVATE
    offline_ai_core
    ace_napi.z
    ohaudio
    dl
)

if(OI_ARM_PLUGIN AND GGML_CPU_KLEIDIAI)
    target_compile_definitions(offline_ai_napi PRIVATE OI_ARM_PLUGIN=1)
    set_target_properties(offline_ai_napi PROPERTIES OUTPUT_NAME offline_ai_kleidi)
elseif(OI_ARM_DISPATCH)
    target_compile_definitions(offline_ai_napi PRIVATE OI_ARM_DISPATCH=1)
endif()
