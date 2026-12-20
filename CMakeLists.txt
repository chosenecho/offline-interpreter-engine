cmake_minimum_required(VERSION 3.20)
project(offline_ai_core VERSION 0.1.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

option(OFFLINE_AI_BUILD_TESTS "Build native C++17 tests" OFF)
option(ENABLE_LLAMA_CPP "Build the ASR decoder and translator" ON)
option(OFFLINE_AI_BUILD_CLI "Build the offline replay CLI" OFF)
option(OFFLINE_AI_BUILD_HARMONY "Build HarmonyOS N-API adapter" OFF)
set(LLAMA_CPP_DIR "" CACHE PATH "Clean pinned llama.cpp checkout")

# Assertions and diagnostics embed __FILE__ even in stripped mobile binaries.
# Apply the maps before adding llama.cpp so its static libraries use them too.
if((ANDROID OR CMAKE_SYSTEM_NAME STREQUAL "OHOS") AND CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    add_compile_options(
        "$<$<CONFIG:Release>:-ffile-prefix-map=${CMAKE_CURRENT_SOURCE_DIR}/=offline-interpreter-engine/>"
        "$<$<CONFIG:Release>:-ffile-prefix-map=${CMAKE_CURRENT_BINARY_DIR}/=build/>")
    if(LLAMA_CPP_DIR)
        add_compile_options("$<$<CONFIG:Release>:-ffile-prefix-map=${LLAMA_CPP_DIR}/=llama.cpp/>")
    endif()
endif()

if(ENABLE_LLAMA_CPP)
    include(cmake/llama.cmake)
elseif(NOT OFFLINE_AI_BUILD_TESTS OR OFFLINE_AI_BUILD_CLI OR OFFLINE_AI_BUILD_HARMONY OR NOT CMAKE_SOURCE_DIR STREQUAL PROJECT_SOURCE_DIR)
    message(FATAL_ERROR "Disabling inference is only supported for standalone logic tests")
endif()

add_library(offline_ai_core STATIC
    src/campp_engine.cpp
    src/core_session.cpp
    src/inference_scheduler.cpp
    src/interpreter.cpp
    src/kokoro_tts_engine.cpp
    src/qwen3asr_engine.cpp
    src/sentence_committer.cpp
    src/silero_vad_engine.cpp
    src/speaker_clusterer.cpp
    src/text_processing.cpp
    src/transcript_assembler.cpp
    src/translator_engine.cpp
    src/vad_endpoint.cpp
)

target_include_directories(offline_ai_core PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    "${CMAKE_CURRENT_SOURCE_DIR}"
)

if(ANDROID)
    target_link_libraries(offline_ai_core PUBLIC dl)
elseif(UNIX AND NOT APPLE)
    target_link_libraries(offline_ai_core PUBLIC pthread dl)
endif()

if(ENABLE_LLAMA_CPP)
    target_compile_definitions(offline_ai_core PUBLIC ENABLE_LLAMA_CPP=1)
    if(GGML_CPU_KLEIDIAI)
        target_compile_definitions(offline_ai_core PRIVATE OI_BUILD_KLEIDIAI=1)
    endif()
    if(GGML_AVX2)
        target_compile_definitions(offline_ai_core PRIVATE OI_BUILD_AVX2=1)
    endif()
    target_link_libraries(offline_ai_core PUBLIC llama)
endif()

if(OFFLINE_AI_BUILD_CLI)
    add_executable(simulate_pcm tools/simulate_pcm.cpp)
    target_link_libraries(simulate_pcm PRIVATE offline_ai_core)
    add_executable(interpreter_probe tools/interpreter_probe.cpp)
    target_link_libraries(interpreter_probe PRIVATE offline_ai_core)
    add_executable(pcm_example examples/pcm.cpp)
    target_link_libraries(pcm_example PRIVATE offline_ai_core)
endif()

if(ANDROID AND ENABLE_LLAMA_CPP)
    add_library(offline_interpreter_jni SHARED android/jni.cpp)
    if(GGML_CPU_KLEIDIAI)
        set_target_properties(offline_interpreter_jni PROPERTIES OUTPUT_NAME offline_interpreter_kleidi)
    elseif(ANDROID_ABI STREQUAL "arm64-v8a")
        add_library(offline_arm_probe SHARED android/arm_probe.cpp)
    endif()
    target_link_libraries(offline_interpreter_jni PRIVATE offline_ai_core)
    target_link_options(offline_interpreter_jni PRIVATE -Wl,--exclude-libs,ALL -Wl,--gc-sections)
endif()

if(OFFLINE_AI_BUILD_HARMONY)
    add_subdirectory(harmony)
endif()

if(OFFLINE_AI_BUILD_TESTS)
    enable_testing()
    if(OFFLINE_AI_BUILD_CLI)
        add_executable(test_replay_sdk tests/test_replay_sdk.cpp tests/soak_sdk.cpp)
        target_link_libraries(test_replay_sdk PRIVATE offline_ai_core)
        target_compile_options(test_replay_sdk PRIVATE -UNDEBUG)
    endif()
    add_executable(test_native_core tests/test_native_core.cpp)
    target_link_libraries(test_native_core PRIVATE offline_ai_core)
    add_test(NAME native_core_unit_tests COMMAND test_native_core)

    add_executable(test_core_logic tests/test_core_logic.cpp)
    target_link_libraries(test_core_logic PRIVATE offline_ai_core)
    add_test(NAME core_logic_unit_tests COMMAND test_core_logic)

    add_executable(test_property_suite tests/test_property_suite.cpp)
    target_link_libraries(test_property_suite PRIVATE offline_ai_core)
    add_test(NAME property_based_tests COMMAND test_property_suite)
    add_executable(test_sdk tests/test_sdk.c)
    target_link_libraries(test_sdk PRIVATE offline_ai_core)
    add_test(NAME sdk_c_api COMMAND test_sdk)
    if(NOT CMAKE_CROSSCOMPILING)
        add_executable(test_replay_driver tests/test_replay_driver.cpp tests/test_replay_sdk.cpp tests/soak_sdk.cpp)
        target_compile_definitions(test_replay_driver PRIVATE OI_REPLAY_EMBEDDED=1)
        target_compile_options(test_replay_driver PRIVATE -UNDEBUG)
        target_link_libraries(test_replay_driver PRIVATE offline_ai_core)
        add_test(NAME replay_driver COMMAND test_replay_driver)
        set_tests_properties(replay_driver PROPERTIES TIMEOUT 15)
        add_executable(test_ohos_output tests/test_ohos_output.cpp)
        target_link_libraries(test_ohos_output PRIVATE offline_ai_core)
        target_compile_options(test_ohos_output PRIVATE -UNDEBUG)
        add_test(NAME ohos_output_simulation COMMAND test_ohos_output)
        set_tests_properties(ohos_output_simulation PROPERTIES TIMEOUT 15)
    endif()
    foreach(test IN ITEMS test_native_core test_core_logic test_property_suite test_sdk)
        target_compile_options(${test} PRIVATE -UNDEBUG)
    endforeach()
    if(CMAKE_SYSTEM_NAME STREQUAL "OHOS")
        add_subdirectory(harmony/validation EXCLUDE_FROM_ALL)
    endif()
endif()
