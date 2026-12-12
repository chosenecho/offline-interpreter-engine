# Offline builds only. The caller supplies an immutable, versioned checkout.
if(NOT EXISTS "${LLAMA_CPP_DIR}/.git" OR NOT EXISTS "${LLAMA_CPP_DIR}/include/llama.h"
   OR NOT EXISTS "${LLAMA_CPP_DIR}/ggml/include/ggml-cpu.h")
    message(FATAL_ERROR "Set LLAMA_CPP_DIR to the complete checkout pinned in cmake/llama-revision.txt")
endif()
file(STRINGS "${CMAKE_CURRENT_LIST_DIR}/llama-revision.txt" expected_rev LIMIT_COUNT 1)
find_package(Git REQUIRED)
execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${LLAMA_CPP_DIR}" rev-parse HEAD
    OUTPUT_VARIABLE actual_rev OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
if(NOT actual_rev STREQUAL expected_rev)
    message(FATAL_ERROR "Expected llama.cpp ${expected_rev}, found ${actual_rev}")
endif()
execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${LLAMA_CPP_DIR}" status --porcelain --untracked-files=all
    OUTPUT_VARIABLE dirty OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
if(NOT dirty STREQUAL "")
    message(FATAL_ERROR "Pinned llama.cpp checkout is not clean: ${LLAMA_CPP_DIR}")
endif()

# Keep dependency defaults local to avoid changing shared-library settings of consumers.
function(offline_ai_add_llama)
    foreach(opt IN ITEMS BUILD_SHARED_LIBS LLAMA_BUILD_TESTS LLAMA_BUILD_TOOLS
            LLAMA_BUILD_EXAMPLES LLAMA_BUILD_SERVER LLAMA_CURL LLAMA_OPENSSL
            GGML_OPENMP GGML_VULKAN GGML_CUDA GGML_NATIVE GGML_LLAMAFILE)
        set(${opt} OFF)
    endforeach()
    add_subdirectory("${LLAMA_CPP_DIR}" llama_build EXCLUDE_FROM_ALL)
    if(GGML_CPU_KLEIDIAI)
        # Check the sources actually compiled, including a FetchContent cache hit.
        # Hash sorted SHA256SUMS lines relative to kai/ using LF separators.
        set(kai "${KleidiAI_SOURCE_DIR}/kai")
        file(GLOB_RECURSE files RELATIVE "${kai}" "${kai}/*")
        list(SORT files)
        set(sums "")
        foreach(path IN LISTS files)
            file(SHA256 "${kai}/${path}" sha)
            string(APPEND sums "${sha}  ${path}\n")
        endforeach()
        string(SHA256 actual "${sums}")
        file(READ "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../third_party/mobile-runtime-lock.json" runtime_lock)
        string(JSON expected GET "${runtime_lock}" kleidiKaiTreeSha256)
        if(NOT actual STREQUAL expected)
            message(FATAL_ERROR "KleidiAI kai/ sources do not match the reviewed archive")
        endif()
    endif()
    if(CMAKE_SYSTEM_NAME STREQUAL "OHOS")
        target_compile_options(ggml-cpu PRIVATE -include "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/ohos_compat.h")
    endif()
endfunction()
offline_ai_add_llama()
