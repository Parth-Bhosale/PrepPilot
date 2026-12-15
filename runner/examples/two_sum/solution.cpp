#include <iostream>
#include <unordered_map>

int main() {
    long long n, target;
    std::cin >> n >> target;
    std::unordered_map<long long, int> seen;
    for (int i = 0; i < n; i++) {
        long long value;
        std::cin >> value;
        auto it = seen.find(target - value);
        if (it != seen.end()) { std::cout << it->second << " " << i << "\n"; return 0; }
        seen[value] = i;
    }
}
