// Stateless replay of the production sentence split predicate. No models required.
#include "offline_ai/speaker_clusterer.h"
#include <iostream>

int main() {
    int relationship, clusters, samples, low;
    float sim, margin, overlap;
    while (std::cin >> relationship >> sim >> margin >> clusters >> samples >> low >> overlap) {
        const char* candidate = relationship == 0 ? "" : relationship == 1 ? "A" : "B";
        offline_ai::ClusterMatchProbe probe{candidate, sim, margin, clusters};
        std::cout << offline_ai::SpeakerSwitchAnalyzer::split_from_probe(
            probe, "A", samples / 16000.0f, low != 0, overlap) << '\n';
    }
    return std::cin.eof() ? 0 : 1;
}
