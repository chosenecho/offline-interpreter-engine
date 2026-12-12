#ifdef NDEBUG
#error Native tests require assertions
#endif
#include "offline_interpreter.h"
#include <assert.h>

int main(void) {
    oi_callbacks callbacks = {0};
    oi_session* s = oi_create(callbacks);
    assert(s != NULL);
    assert(oi_start(NULL, "zh", 0) == OI_INVALID_ARGUMENT);
    assert(oi_start(s, "zh", 0) == OI_INVALID_STATE);
    assert(oi_push(s, NULL, 0) == OI_INVALID_STATE);
    assert(oi_pause(s, 1) == OI_INVALID_STATE);
    assert(oi_finish(s) == OI_INVALID_STATE);
    assert(oi_load(s, NULL, 0) == OI_INVALID_ARGUMENT);
    assert(oi_load(s, "unused", 1) == OI_INVALID_ARGUMENT);
    assert(oi_load(s, "/missing/oi-test-models", 0) == OI_MODEL_ERROR);
    assert(oi_stop(s) == OI_OK);
    assert(oi_stop(s) == OI_OK);
    oi_destroy(s);
    oi_destroy(NULL);
    return 0;
}
