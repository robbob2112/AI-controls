#include <ggml-backend.h>
#include <cstdio>

int main() {
    ggml_backend_load_all();
    for (size_t index = 0; index < ggml_backend_dev_count(); ++index) {
        ggml_backend_dev_props properties{};
        ggml_backend_dev_get_props(ggml_backend_dev_get(index), &properties);
        if (properties.name && properties.device_id) {
            std::printf("%s %s\n", properties.name, properties.device_id);
        }
    }
}
