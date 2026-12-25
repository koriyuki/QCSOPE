// QCSOPE C++ 核心 kernel（spec §8.6、§23.5、CP16 AC-16.1）。
// QCSOPE C++ core kernels (spec §8.6, §23.5, CP16 AC-16.1).
//
// 每個函式與 qcsope/kernels 中的 NumPy 參考實作逐步對應，並以 tests/conformance/*.npz 驗證。
// Each function mirrors the NumPy reference in qcsope/kernels step by step and is checked against
// tests/conformance/*.npz. 純函式；就地 kernel（frame_*）只修改傳入的陣列；不產生亂數。
// Pure functions; in-place kernels (frame_*) only modify the arrays passed in; no randomness.

#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <complex>
#include <cstdint>
#include <cmath>
#include <deque>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace py = pybind11;
using cd = std::complex<double>;
using CArr = py::array_t<cd, py::array::c_style | py::array::forcecast>;
using FArr = py::array_t<double, py::array::c_style | py::array::forcecast>;
using IArr = py::array_t<std::int64_t, py::array::c_style | py::array::forcecast>;
using BArr = py::array_t<bool, py::array::c_style | py::array::forcecast>;
using UArr = py::array_t<std::uint64_t, py::array::c_style>;  // 就地：不得轉型 / in place: no cast

namespace {

// ---------------------------------------------------------------- permanent (Glynn, Gray code)
// a(i, j) = p[i * rs + j * cs]
cd perm_glynn_ptr(const cd *p, py::ssize_t n, py::ssize_t rs, py::ssize_t cs) {
  if (n == 0) return cd(1.0, 0.0);
  if (n == 1) return p[0];
  auto at = [&](py::ssize_t i, py::ssize_t j) { return p[i * rs + j * cs]; };
  std::vector<cd> row(n);
  for (py::ssize_t j = 0; j < n; ++j) {
    cd s = 0.0;
    for (py::ssize_t i = 0; i < n; ++i) s += at(i, j);
    row[j] = s;
  }
  std::vector<double> delta(n, 1.0);
  auto prod = [&]() {
    cd q = 1.0;
    for (py::ssize_t j = 0; j < n; ++j) q *= row[j];
    return q;
  };
  cd total = prod();
  double sgn = 1.0;
  std::uint64_t gray_prev = 0;
  const std::uint64_t count = std::uint64_t(1) << (n - 1);
  for (std::uint64_t k = 1; k < count; ++k) {
    const std::uint64_t gray = k ^ (k >> 1);
    const std::uint64_t diff = gray ^ gray_prev;
    gray_prev = gray;
    int j = 0;
    while ((diff >> j) != 1) ++j;
    j += 1;  // 翻轉 δ_j（j = 1..n−1）/ flip δ_j
    delta[j] = -delta[j];
    for (py::ssize_t c = 0; c < n; ++c) row[c] += 2.0 * delta[j] * at(j, c);
    sgn = -sgn;
    total += sgn * prod();
  }
  return total / std::ldexp(1.0, int(n - 1));
}

// 2^n 項的和以 64 位元計數 / the sums of 2^n terms are counted in 64 bits
void check_permanent_size(py::ssize_t n) {
  if (n > 62) throw py::value_error("permanent supports n <= 62 / 永久式只支援 n <= 62");
}

cd permanent_glynn(const CArr &a_in) {
  if (a_in.ndim() != 2 || a_in.shape(0) != a_in.shape(1))
    throw py::value_error("permanent needs a square matrix / 永久式需要方陣");
  const py::ssize_t n = a_in.shape(0);
  check_permanent_size(n);
  return perm_glynn_ptr(a_in.data(), n, n, 1);
}

CArr permanent_glynn_batch(const CArr &a_in) {
  if (a_in.ndim() != 3 || a_in.shape(1) != a_in.shape(2))
    throw py::value_error("batch permanent needs shape (N, n, n) / 需要 (N, n, n)");
  const py::ssize_t nm = a_in.shape(0), n = a_in.shape(1);
  check_permanent_size(n);
  CArr out(nm);
  cd *o = out.mutable_data();
  const cd *a = a_in.data();
  for (py::ssize_t b = 0; b < nm; ++b) o[b] = perm_glynn_ptr(a + b * n * n, n, n, 1);
  return out;
}

cd permanent_ryser(const CArr &a_in) {
  if (a_in.ndim() != 2 || a_in.shape(0) != a_in.shape(1))
    throw py::value_error("permanent needs a square matrix / 永久式需要方陣");
  auto a = a_in.unchecked<2>();
  const py::ssize_t n = a.shape(0);
  check_permanent_size(n);
  if (n == 0) return cd(1.0, 0.0);
  // Σ_{S ⊆ cols} (−1)^{|S|} Π_i Σ_{j∈S} a_ij，乘上 (−1)^n（Gray code 逐欄加減）/ Gray-code Ryser
  std::vector<cd> rs(n, cd(0.0, 0.0));
  cd total = 0.0;
  std::uint64_t gray_prev = 0;
  int size = 0;
  const std::uint64_t count = std::uint64_t(1) << n;
  for (std::uint64_t k = 1; k < count; ++k) {
    const std::uint64_t gray = k ^ (k >> 1);
    const std::uint64_t diff = gray ^ gray_prev;
    int j = 0;
    while ((diff >> j) != 1) ++j;
    const double sg = (gray & diff) ? 1.0 : -1.0;
    size += (gray & diff) ? 1 : -1;
    gray_prev = gray;
    for (py::ssize_t i = 0; i < n; ++i) rs[i] += sg * a(i, j);
    cd prod = 1.0;
    for (py::ssize_t i = 0; i < n; ++i) prod *= rs[i];
    total += (size % 2 ? -1.0 : 1.0) * prod;
  }
  return (n % 2 ? -1.0 : 1.0) * total;
}

// ---------------------------------------------------------------- state vector
int n_qubits(py::ssize_t size) {
  int n = 0;
  while ((py::ssize_t(1) << n) < size) ++n;
  if (size < 2 || (py::ssize_t(1) << n) != size)
    throw py::value_error("psi must be c128[2^n] with n >= 1 / psi 必須是長度 2^n 的向量");
  return n;
}

CArr sv_apply_1q(const CArr &psi_in, std::int64_t q, const CArr &k_in) {
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D / psi 須為一維");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q < 0 || q >= n) throw py::value_error("qubit index out of range / qubit 索引超出範圍");
  if (k_in.size() != 4) throw py::value_error("K must be 2x2 / K 須為 2x2");
  const cd *psi = psi_in.data();
  const cd *k = k_in.data();
  CArr out(size);
  cd *o = out.mutable_data();
  const py::ssize_t stride = py::ssize_t(1) << (n - 1 - q);
  for (py::ssize_t i = 0; i < size; ++i) {
    if (i & stride) continue;
    const cd a0 = psi[i], a1 = psi[i | stride];
    o[i] = k[0] * a0 + k[1] * a1;
    o[i | stride] = k[2] * a0 + k[3] * a1;
  }
  return out;
}

CArr sv_apply_2q(const CArr &psi_in, std::int64_t q0, std::int64_t q1, const CArr &k_in) {
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D / psi 須為一維");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q0 < 0 || q0 >= n || q1 < 0 || q1 >= n || q0 == q1)
    throw py::value_error("need two distinct qubits in range / 需要兩個不同且有效的 qubit");
  if (k_in.size() != 16) throw py::value_error("K must be 4x4 / K 須為 4x4");
  const cd *psi = psi_in.data();
  const cd *k = k_in.data();
  CArr out(size);
  cd *o = out.mutable_data();
  const py::ssize_t s0 = py::ssize_t(1) << (n - 1 - q0);
  const py::ssize_t s1 = py::ssize_t(1) << (n - 1 - q1);
  for (py::ssize_t i = 0; i < size; ++i) {
    if ((i & s0) || (i & s1)) continue;
    const py::ssize_t idx[4] = {i, i | s1, i | s0, i | s0 | s1};  // |b0 b1⟩ = 00, 01, 10, 11
    cd a[4];
    for (int r = 0; r < 4; ++r) a[r] = psi[idx[r]];
    for (int r = 0; r < 4; ++r) {
      cd s = 0.0;
      for (int c = 0; c < 4; ++c) s += k[4 * r + c] * a[c];
      o[idx[r]] = s;
    }
  }
  return out;
}

py::tuple sv_measure_project(const CArr &psi_in, std::int64_t q, const CArr &p_in) {
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D / psi 須為一維");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q < 0 || q >= n) throw py::value_error("qubit index out of range / qubit 索引超出範圍");
  if (p_in.size() != 4) throw py::value_error("P must be 2x2 / P 須為 2x2");
  const cd *psi = psi_in.data();
  // 秩 1 的 K = s|u><v|：剩餘態為 w·psi，w = u^† K（u 取 K 範數最大的行）/ rank-1 K: w = u^dagger K
  const cd *k = p_in.data();
  const double c0 = std::norm(k[0]) + std::norm(k[2]);
  const double c1 = std::norm(k[1]) + std::norm(k[3]);
  const double nrm2 = c0 + c1;
  cd r0 = 0.0, r1 = 0.0;
  if (nrm2 > 0.0) {
    if (std::abs(k[0] * k[3] - k[1] * k[2]) > 1e-12 * nrm2)
      throw py::value_error("measurement operator must have rank 1 / 量測算符的秩必須為 1");
    const bool first = c0 >= c1;
    const double cn = std::sqrt(first ? c0 : c1);
    const cd u0 = (first ? k[0] : k[1]) / cn, u1 = (first ? k[2] : k[3]) / cn;
    r0 = std::conj(u0) * k[0] + std::conj(u1) * k[2];
    r1 = std::conj(u0) * k[1] + std::conj(u1) * k[3];
  }
  const py::ssize_t stride = py::ssize_t(1) << (n - 1 - q);
  const py::ssize_t hi_n = py::ssize_t(1) << q;
  CArr out(size / 2);
  cd *o = out.mutable_data();
  double prob = 0.0;
  for (py::ssize_t hi = 0; hi < hi_n; ++hi)
    for (py::ssize_t lo = 0; lo < stride; ++lo) {
      const py::ssize_t i = hi * 2 * stride + lo;
      const cd v = r0 * psi[i] + r1 * psi[i + stride];
      o[hi * stride + lo] = v;
      prob += std::norm(v);
    }
  const py::ssize_t m = size / 2;
  if (prob > 0.0) {
    const double s = std::sqrt(prob);
    for (py::ssize_t j = 0; j < m; ++j) o[j] /= s;
  } else {
    for (py::ssize_t j = 0; j < m; ++j) o[j] = 0.0;
  }
  return py::make_tuple(out, prob);
}

// ---------------------------------------------------------------- Pauli frames
void check_frame(const UArr &a, const char *name) {
  if (a.ndim() != 2) throw py::value_error(std::string(name) + " must be u64[n, w] / 須為 u64[n, w]");
  if (!(a.flags() & py::array::c_style))
    throw py::value_error(std::string(name) + " must be C-contiguous / 須為 C 連續");
}

void check_same_shape(const UArr &x, const UArr &a, const char *name) {
  if (a.shape(0) != x.shape(0) || a.shape(1) != x.shape(1))
    throw py::value_error(std::string(name) + " must have the shape of X / 形狀須與 X 相同");
}

void frame_cz_layer(UArr x, UArr z, const IArr &pairs_in) {
  check_frame(x, "X");
  check_frame(z, "Z");
  check_same_shape(x, z, "Z");
  const py::ssize_t n = x.shape(0), w = x.shape(1);
  auto X = x.mutable_unchecked<2>();
  auto Z = z.mutable_unchecked<2>();
  if (pairs_in.size() % 2 != 0) throw py::value_error("pairs must be i64[p, 2] / pairs 須為 i64[p, 2]");
  const std::int64_t *p = pairs_in.data();
  const py::ssize_t np_ = pairs_in.size() / 2;
  // 先檢查全部索引：出錯時陣列維持原狀 / check every index first: on error the arrays stay unchanged
  for (py::ssize_t k = 0; k < 2 * np_; ++k)
    if (p[k] < 0 || p[k] >= n) throw py::value_error("pair index out of range / pair 索引超出範圍");
  for (py::ssize_t k = 0; k < np_; ++k) {
    const std::int64_t a = p[2 * k], b = p[2 * k + 1];
    for (py::ssize_t j = 0; j < w; ++j) {
      const std::uint64_t xa = X(a, j);
      Z(a, j) ^= X(b, j);
      Z(b, j) ^= xa;
    }
  }
}

// SplitMix64 finalizer (Steele, Lea & Flood 2014); unsigned arithmetic wraps mod 2^64.
inline std::uint64_t splitmix64(std::uint64_t v) {
  v = (v ^ (v >> 30)) * 0xBF58476D1CE4E5B9ULL;
  v = (v ^ (v >> 27)) * 0x94D049BB133111EBULL;
  return v ^ (v >> 31);
}

void frame_inject(UArr x, UArr z, UArr e, const FArr &probs_in, const UArr &rand_in) {
  check_frame(x, "X");
  check_frame(z, "Z");
  check_frame(e, "E");
  check_same_shape(x, z, "Z");
  check_same_shape(x, e, "E");
  const py::ssize_t n = x.shape(0), w = x.shape(1);
  if (probs_in.size() != 4 * n) throw py::value_error("probs must be f64[n, 4] / probs 須為 f64[n, 4]");
  if (rand_in.ndim() != 3 || rand_in.shape(0) != n || rand_in.shape(1) != w || rand_in.shape(2) != 4)
    throw py::value_error("rand must be u64[n, w, 4] / rand 須為 u64[n, w, 4]");
  auto X = x.mutable_unchecked<2>();
  auto Z = z.mutable_unchecked<2>();
  auto E = e.mutable_unchecked<2>();
  auto K = rand_in.unchecked<3>();
  const double *pr = probs_in.data();
  const std::uint64_t gamma = 0x9E3779B97F4A7C15ULL;
  const double scale = 1.0 / 9007199254740992.0;  // 2^-53
  for (py::ssize_t i = 0; i < n; ++i) {
    const double px = pr[4 * i], py_ = pr[4 * i + 1], pz = pr[4 * i + 2], pe = pr[4 * i + 3];
    const double cxy = px + py_, cxyz = (px + py_) + pz;
    for (py::ssize_t j = 0; j < w; ++j) {
      for (std::uint64_t b = 0; b < 64; ++b) {
        double v[4];
        for (int k = 0; k < 4; ++k)
          v[k] = static_cast<double>(splitmix64(K(i, j, k) + (b + 1) * gamma) >> 11) * scale;
        const bool is_x = v[0] < px;
        const bool is_y = v[0] >= px && v[0] < cxy;
        const bool is_z = v[0] >= cxy && v[0] < cxyz;
        const bool hit = v[1] < pe;
        const bool fx = (is_x || is_y) != (hit && v[2] < 0.5);
        const bool fz = (is_z || is_y) != (hit && v[3] < 0.5);
        const std::uint64_t bit = std::uint64_t(1) << b;
        if (fx) X(i, j) ^= bit;
        if (fz) Z(i, j) ^= bit;
        if (hit) E(i, j) |= bit;
      }
    }
  }
}

// ---------------------------------------------------------------- union-find decoder
std::int64_t find(std::vector<std::int64_t> &parent, std::int64_t v) {
  std::int64_t root = v;
  while (parent[root] != root) root = parent[root];
  while (parent[v] != root) {
    const std::int64_t next = parent[v];
    parent[v] = root;
    v = next;
  }
  return root;
}

BArr uf_decode(const IArr &edges_in, const BArr &erased_in, const BArr &syndrome_in, const BArr &boundary_in) {
  if (edges_in.size() % 2 != 0) throw py::value_error("edges must be i64[e, 2] / edges 須為 i64[e, 2]");
  const py::ssize_t ne = edges_in.size() / 2;
  const py::ssize_t nv = boundary_in.size();
  if (erased_in.size() != ne) throw py::value_error("erased must be bool[e] / erased 須為 bool[e]");
  if (syndrome_in.size() != nv) throw py::value_error("syndrome must be bool[v] / syndrome 須為 bool[v]");
  const std::int64_t *ed = edges_in.data();
  const bool *er = erased_in.data();
  const bool *bnd = boundary_in.data();
  std::vector<char> defect(nv);
  for (py::ssize_t v = 0; v < nv; ++v) defect[v] = syndrome_in.data()[v] && !bnd[v];
  for (py::ssize_t k = 0; k < 2 * ne; ++k)
    if (ed[k] < 0 || ed[k] >= nv) throw py::value_error("edge vertex out of range / 邊的頂點超出範圍");
  std::vector<int> support(ne);
  for (py::ssize_t k = 0; k < ne; ++k) support[k] = er[k] ? 2 : 0;
  std::vector<std::int64_t> lab(nv), parent(nv);
  bool done = false;
  for (py::ssize_t it = 0; it < 4 * nv + 4; ++it) {
    for (py::ssize_t v = 0; v < nv; ++v) parent[v] = v;
    for (py::ssize_t k = 0; k < ne; ++k) {
      if (support[k] < 2) continue;
      const std::int64_t a = find(parent, ed[2 * k]), b = find(parent, ed[2 * k + 1]);
      if (a != b) parent[std::max(a, b)] = std::min(a, b);
    }
    for (py::ssize_t v = 0; v < nv; ++v) lab[v] = find(parent, v);
    std::vector<int> par(nv, 0);
    std::vector<char> has_b(nv, 0);
    for (py::ssize_t v = 0; v < nv; ++v) {
      par[lab[v]] ^= defect[v] ? 1 : 0;
      if (bnd[v]) has_b[lab[v]] = 1;
    }
    std::vector<char> odd(nv);
    bool any = false;
    for (py::ssize_t v = 0; v < nv; ++v) {
      odd[v] = par[lab[v]] == 1 && !has_b[lab[v]];
      any = any || odd[v];
    }
    if (!any) {
      done = true;
      break;
    }
    for (py::ssize_t k = 0; k < ne; ++k) {
      if (support[k] >= 2) continue;
      support[k] = std::min(2, support[k] + int(odd[ed[2 * k]]) + int(odd[ed[2 * k + 1]]));
    }
  }
  if (!done)
    throw py::value_error("uf_decode: an odd cluster cannot reach a boundary or partner / 無法中和奇叢集");
  // peeling
  std::vector<std::vector<std::pair<std::int64_t, std::int64_t>>> adj(nv);
  for (py::ssize_t k = 0; k < ne; ++k) {
    if (support[k] < 2) continue;
    const std::int64_t u = ed[2 * k], v = ed[2 * k + 1];
    adj[u].emplace_back(k, v);
    adj[v].emplace_back(k, u);
  }
  std::vector<std::int64_t> roots;
  for (py::ssize_t v = 0; v < nv; ++v)
    if (bnd[v]) roots.push_back(v);
  for (py::ssize_t v = 0; v < nv; ++v)
    if (!bnd[v]) roots.push_back(v);
  std::vector<char> seen(nv, 0);
  std::vector<std::int64_t> pedge(nv, -1), pvtx(nv, -1);
  BArr out(ne);
  bool *corr = out.mutable_data();
  for (py::ssize_t k = 0; k < ne; ++k) corr[k] = false;
  std::vector<char> d(defect);
  for (std::int64_t root : roots) {
    if (seen[root] || adj[root].empty()) continue;
    seen[root] = 1;
    std::vector<std::int64_t> order{root};
    std::deque<std::int64_t> queue{root};
    while (!queue.empty()) {
      const std::int64_t u = queue.front();
      queue.pop_front();
      for (const auto &kv : adj[u]) {
        const std::int64_t v = kv.second;
        if (!seen[v]) {
          seen[v] = 1;
          pedge[v] = kv.first;
          pvtx[v] = u;
          order.push_back(v);
          queue.push_back(v);
        }
      }
    }
    for (std::size_t r = order.size(); r-- > 1;) {
      const std::int64_t v = order[r];
      if (d[v] && !bnd[v]) {
        corr[pedge[v]] = !corr[pedge[v]];
        d[v] = 0;
        d[pvtx[v]] = !d[pvtx[v]];
      }
    }
  }
  return out;
}

// ---------------------------------------------------------------- Lindblad right-hand side
CArr lindblad_rhs(const CArr &rho_in, const CArr &h_in, const CArr &ls_in) {
  if (rho_in.ndim() != 2 || rho_in.shape(0) != rho_in.shape(1) || rho_in.shape(0) < 1)
    throw py::value_error("rho must be c128[d, d] with d >= 1 / rho 須為 c128[d, d]，d >= 1");
  const py::ssize_t d = rho_in.shape(0);
  if (h_in.ndim() != 2 || h_in.shape(0) != d || h_in.shape(1) != d)
    throw py::value_error("H must be c128[d, d] / H 須為 c128[d, d]");
  if (ls_in.ndim() != 3 || ls_in.shape(1) != d || ls_in.shape(2) != d)
    throw py::value_error("L must be c128[k, d, d] / L 須為 c128[k, d, d]");
  const py::ssize_t nk = ls_in.size() / (d * d);
  const cd *rho = rho_in.data(), *h = h_in.data(), *ls = ls_in.data();
  const cd mi(0.0, -1.0);
  CArr out({d, d});
  cd *o = out.mutable_data();
  auto mm = [d](const cd *a, const cd *b, cd *c) {
    for (py::ssize_t i = 0; i < d; ++i)
      for (py::ssize_t j = 0; j < d; ++j) {
        cd s = 0.0;
        for (py::ssize_t k = 0; k < d; ++k) s += a[i * d + k] * b[k * d + j];
        c[i * d + j] = s;
      }
  };
  std::vector<cd> t1(d * d), t2(d * d), cdag(d * d), cdc(d * d), t3(d * d);
  mm(h, rho, t1.data());
  mm(rho, h, t2.data());
  for (py::ssize_t i = 0; i < d * d; ++i) o[i] = mi * (t1[i] - t2[i]);
  for (py::ssize_t k = 0; k < nk; ++k) {
    const cd *c = ls + k * d * d;
    for (py::ssize_t i = 0; i < d; ++i)
      for (py::ssize_t j = 0; j < d; ++j) cdag[i * d + j] = std::conj(c[j * d + i]);
    mm(cdag.data(), c, cdc.data());
    mm(c, rho, t1.data());
    mm(t1.data(), cdag.data(), t3.data());  // L ρ L†
    mm(cdc.data(), rho, t1.data());
    mm(rho, cdc.data(), t2.data());
    for (py::ssize_t i = 0; i < d * d; ++i) o[i] += t3[i] - 0.5 * (t1[i] + t2[i]);
  }
  return out;
}

// ---------------------------------------------------------------- optics
FArr sellmeier_n(const FArr &lam_in, const FArr &b_in, const FArr &c_in) {
  const py::ssize_t k = lam_in.size(), j = b_in.size();
  if (c_in.size() != j) throw py::value_error("B and C must have the same length / B 與 C 長度須相同");
  const double *lam = lam_in.data(), *b = b_in.data(), *c = c_in.data();
  FArr out(k);
  double *o = out.mutable_data();
  for (py::ssize_t i = 0; i < k; ++i) {
    const double l2 = lam[i] * lam[i];
    double n2 = 1.0;
    for (py::ssize_t t = 0; t < j; ++t) n2 += b[t] * l2 / (l2 - c[t]);
    o[i] = n2 > 0.0 ? std::sqrt(n2) : std::numeric_limits<double>::quiet_NaN();
  }
  return out;
}

// 單邊 Jacobi SVD：右乘旋轉使 A V 的各欄正交，回傳時 a = S V（欄 k 的範數為 σ_k）、v = V /
// one-sided Jacobi SVD: rotations from the right make the columns of A V orthogonal; on return a = S V
// (column k has norm σ_k) and v = V
void one_sided_jacobi(std::vector<cd> &a, std::vector<cd> &v, py::ssize_t m) {
  v.assign(m * m, cd(0.0, 0.0));
  for (py::ssize_t i = 0; i < m; ++i) v[i * m + i] = 1.0;
  const double eps = std::numeric_limits<double>::epsilon();
  for (int sweep = 0; sweep < 100; ++sweep) {
    bool rotated = false;
    for (py::ssize_t p = 0; p < m; ++p) {
      for (py::ssize_t q = p + 1; q < m; ++q) {
        double app = 0.0, aqq = 0.0;
        cd apq = 0.0;
        for (py::ssize_t k = 0; k < m; ++k) {
          app += std::norm(a[k * m + p]);
          aqq += std::norm(a[k * m + q]);
          apq += std::conj(a[k * m + p]) * a[k * m + q];
        }
        const double ab = std::abs(apq);
        if (ab == 0.0 || ab <= eps * std::sqrt(app) * std::sqrt(aqq)) continue;  // 已正交 / orthogonal
        rotated = true;
        const cd ph = apq / ab;
        const double zeta = (aqq - app) / (2.0 * ab);
        const double t = std::abs(zeta) > 1e150
                             ? 0.5 / zeta
                             : (zeta >= 0 ? 1.0 : -1.0) / (std::abs(zeta) + std::sqrt(1.0 + zeta * zeta));
        const double c = 1.0 / std::sqrt(1.0 + t * t), s = t * c;
        // G = diag(1, conj(ph)) · [[c, s], [−s, c]]
        const cd g10 = -s * std::conj(ph), g11 = c * std::conj(ph);
        for (std::vector<cd> *b : {&a, &v})
          for (py::ssize_t k = 0; k < m; ++k) {
            const cd x = (*b)[k * m + p], y = (*b)[k * m + q];
            (*b)[k * m + p] = c * x + g10 * y;
            (*b)[k * m + q] = s * x + g11 * y;
          }
      }
    }
    if (!rotated) break;
  }
}

// U = [[S, W D W†], [V D V†, −S†]]，D = √(1 − Σ²)。兩個補塊用同一個 SVD 的 σ，所以 S 接近么正時 U 仍在機器
// 精度內么正。W D W† = I − Σ_k (1 − d_k) w_k w_k†，σ_k 小時用 (1 − d)/σ² = 1/(1 + d)，不需補 S 的零空間。
// Both complements use the σ of one SVD, so U is unitary to machine precision even when S nearly is.
// W D W† = I − Σ_k (1 − d_k) w_k w_k†; for small σ_k, (1 − d)/σ² = 1/(1 + d) avoids completing S's null space.
CArr dilate_lossy(const CArr &s_in) {
  if (s_in.ndim() != 2 || s_in.shape(0) != s_in.shape(1)) throw py::value_error("S must be square / S 須為方陣");
  const py::ssize_t m = s_in.shape(0);
  const cd *s = s_in.data();
  for (py::ssize_t i = 0; i < m * m; ++i)
    if (!std::isfinite(s[i].real()) || !std::isfinite(s[i].imag()))
      throw py::value_error("S must be finite / S 必須是有限數");
  std::vector<cd> a(s, s + m * m), v;
  one_sided_jacobi(a, v, m);
  // 1 − σ² ≤ gap 視為無損（與 NumPy 參考相同）/ 1 − σ² ≤ gap counts as lossless, as in the NumPy reference
  const double gap = 64.0 * std::numeric_limits<double>::epsilon();
  std::vector<cd> top(m * m, cd(0.0, 0.0)), bot(m * m, cd(0.0, 0.0));
  for (py::ssize_t i = 0; i < m; ++i) top[i * m + i] = 1.0;
  for (py::ssize_t k = 0; k < m; ++k) {
    double s2 = 0.0, v2 = 0.0;
    for (py::ssize_t i = 0; i < m; ++i) {
      s2 += std::norm(a[i * m + k]);
      v2 += std::norm(v[i * m + k]);
    }
    s2 /= v2;  // 旋轉累積的捨入 / the rounding accumulated by the rotations
    const double d = 1.0 - s2 > gap ? std::sqrt(1.0 - s2) : 0.0;
    const double f = (s2 > 0.5 ? (1.0 - d) / s2 : 1.0 / (1.0 + d)) / v2;
    for (py::ssize_t i = 0; i < m; ++i)
      for (py::ssize_t j = 0; j < m; ++j) {
        top[i * m + j] -= f * a[i * m + k] * std::conj(a[j * m + k]);
        bot[i * m + j] += d / v2 * v[i * m + k] * std::conj(v[j * m + k]);
      }
  }
  CArr out({2 * m, 2 * m});
  cd *o = out.mutable_data();
  const py::ssize_t n2 = 2 * m;
  for (py::ssize_t i = 0; i < m; ++i)
    for (py::ssize_t j = 0; j < m; ++j) {
      o[i * n2 + j] = s[i * m + j];
      o[i * n2 + m + j] = top[i * m + j];
      o[(m + i) * n2 + j] = bot[i * m + j];
      o[(m + i) * n2 + m + j] = -std::conj(s[j * m + i]);
    }
  return out;
}

CArr fock_amplitudes(const CArr &u_in, const IArr &s_in, const IArr &outs_in) {
  if (u_in.ndim() != 2 || u_in.shape(0) != u_in.shape(1)) throw py::value_error("U must be square / U 須為方陣");
  const py::ssize_t m = u_in.shape(0);
  if (s_in.size() != m) throw py::value_error("s must have M entries / s 須有 M 個元素");
  if (outs_in.ndim() != 2 || outs_in.shape(1) != m)
    throw py::value_error("outs must be i64[r, M] / outs 須為 i64[r, M]");
  const py::ssize_t r = outs_in.shape(0);
  const cd *u = u_in.data();
  const std::int64_t *s = s_in.data(), *outs = outs_in.data();
  std::vector<py::ssize_t> cols;
  double norm_in = 1.0;
  for (py::ssize_t k = 0; k < r * m; ++k)
    if (outs[k] < 0) throw py::value_error("occupations must be >= 0 / 佔據數須 >= 0");
  for (py::ssize_t i = 0; i < m; ++i) {
    if (s[i] < 0) throw py::value_error("occupations must be >= 0 / 佔據數須 >= 0");
    check_permanent_size(s[i]);
    cols.insert(cols.end(), std::size_t(s[i]), i);
    check_permanent_size(py::ssize_t(cols.size()));
    norm_in *= std::tgamma(double(s[i]) + 1.0);
  }
  const py::ssize_t n = py::ssize_t(cols.size());
  CArr out(r);
  cd *o = out.mutable_data();
  std::vector<cd> sub(n * n);
  for (py::ssize_t k = 0; k < r; ++k) {
    const std::int64_t *t = outs + k * m;
    std::vector<py::ssize_t> rows;
    double norm = norm_in;
    bool too_many = false;
    for (py::ssize_t j = 0; j < m; ++j) {
      too_many = t[j] > n - py::ssize_t(rows.size());
      if (too_many) break;
      rows.insert(rows.end(), std::size_t(t[j]), j);
      norm *= std::tgamma(double(t[j]) + 1.0);
    }
    if (too_many || py::ssize_t(rows.size()) != n) {  // 光子數不同 / another photon number
      o[k] = 0.0;
      continue;
    }
    for (py::ssize_t a = 0; a < n; ++a)
      for (py::ssize_t b = 0; b < n; ++b) sub[a * n + b] = u[rows[a] * m + cols[b]];
    o[k] = perm_glynn_ptr(sub.data(), n, n, 1) / std::sqrt(norm);
  }
  return out;
}

// ---------------------------------------------------------------- stabilizer tableau (in place)
struct Tab {
  std::uint64_t *xs, *zs, *r;
  py::ssize_t rows, w;
};

Tab tab(UArr &xs, UArr &zs, UArr &r) {
  if (xs.ndim() != 2 || zs.ndim() != 2 || xs.shape(0) != zs.shape(0) || xs.shape(1) != zs.shape(1) ||
      r.ndim() != 1 || r.shape(0) != xs.shape(0))
    throw py::value_error("tableau needs xs, zs: u64[rows, w] and r: u64[rows] / tableau 形狀不符");
  return {xs.mutable_data(), zs.mutable_data(), r.mutable_data(), xs.shape(0), xs.shape(1)};
}

void check_q(const Tab &t, std::int64_t q) {
  if (q < 0 || q >= 64 * t.w) throw py::index_error("qubit out of range / qubit 索引超出範圍");
}

void tableau_h(UArr &xs, UArr &zs, UArr &r, std::int64_t q) {
  Tab t = tab(xs, zs, r);
  check_q(t, q);
  const py::ssize_t w = q >> 6;
  const std::uint64_t m = std::uint64_t(1) << (q & 63);
  for (py::ssize_t i = 0; i < t.rows; ++i) {
    std::uint64_t &x = t.xs[i * t.w + w], &z = t.zs[i * t.w + w];
    const bool xa = x & m, za = z & m;
    t.r[i] ^= std::uint64_t(xa && za);
    if (xa != za) {
      x ^= m;
      z ^= m;
    }
  }
}

void tableau_s(UArr &xs, UArr &zs, UArr &r, std::int64_t q) {
  Tab t = tab(xs, zs, r);
  check_q(t, q);
  const py::ssize_t w = q >> 6;
  const std::uint64_t m = std::uint64_t(1) << (q & 63);
  for (py::ssize_t i = 0; i < t.rows; ++i) {
    const std::uint64_t x = t.xs[i * t.w + w];
    std::uint64_t &z = t.zs[i * t.w + w];
    const bool xa = x & m, za = z & m;
    t.r[i] ^= std::uint64_t(xa && za);
    if (xa) z ^= m;
  }
}

void tableau_cz(UArr &xs, UArr &zs, UArr &r, std::int64_t a, std::int64_t b) {
  if (a == b) throw py::value_error("cz needs two distinct qubits / cz 需要兩個不同的 qubit");
  Tab t = tab(xs, zs, r);
  check_q(t, a);
  check_q(t, b);
  const py::ssize_t wa = a >> 6, wb = b >> 6;
  const std::uint64_t ma = std::uint64_t(1) << (a & 63), mb = std::uint64_t(1) << (b & 63);
  for (py::ssize_t i = 0; i < t.rows; ++i) {
    const bool xa = t.xs[i * t.w + wa] & ma, za = t.zs[i * t.w + wa] & ma;
    const bool xb = t.xs[i * t.w + wb] & mb, zb = t.zs[i * t.w + wb] & mb;
    t.r[i] ^= std::uint64_t(xa && xb && (za != zb));
    if (xb) t.zs[i * t.w + wa] ^= ma;
    if (xa) t.zs[i * t.w + wb] ^= mb;
  }
}

}  // namespace

PYBIND11_MODULE(_kernels, m) {
  m.doc() = "QCSOPE C++ kernels (spec §8.6) / QCSOPE C++ 核心 kernel";
  m.def("permanent_glynn", &permanent_glynn, py::arg("a"));
  m.def("sv_apply_1q", &sv_apply_1q, py::arg("psi"), py::arg("q"), py::arg("k"));
  m.def("sv_apply_2q", &sv_apply_2q, py::arg("psi"), py::arg("q0"), py::arg("q1"), py::arg("k"));
  m.def("sv_measure_project", &sv_measure_project, py::arg("psi"), py::arg("q"), py::arg("p"));
  m.def("frame_cz_layer", &frame_cz_layer, py::arg("x").noconvert(), py::arg("z").noconvert(), py::arg("pairs"));
  m.def("frame_inject", &frame_inject, py::arg("x").noconvert(), py::arg("z").noconvert(), py::arg("e").noconvert(), py::arg("probs"),
        py::arg("rand"));
  m.def("uf_decode", &uf_decode, py::arg("edges"), py::arg("erased"), py::arg("syndrome"),
        py::arg("boundary"));
  m.def("lindblad_rhs", &lindblad_rhs, py::arg("rho"), py::arg("h"), py::arg("ls"));
  m.def("permanent_glynn_batch", &permanent_glynn_batch, py::arg("a"));
  m.def("permanent_ryser", &permanent_ryser, py::arg("a"));
  m.def("sellmeier_n", &sellmeier_n, py::arg("lam_um"), py::arg("b"), py::arg("c"));
  m.def("dilate_lossy", &dilate_lossy, py::arg("s"));
  m.def("fock_amplitudes", &fock_amplitudes, py::arg("u"), py::arg("s"), py::arg("outs"));
  m.def("tableau_h", &tableau_h, py::arg("xs").noconvert(), py::arg("zs").noconvert(), py::arg("r").noconvert(), py::arg("q"));
  m.def("tableau_s", &tableau_s, py::arg("xs").noconvert(), py::arg("zs").noconvert(), py::arg("r").noconvert(), py::arg("q"));
  m.def("tableau_cz", &tableau_cz, py::arg("xs").noconvert(), py::arg("zs").noconvert(), py::arg("r").noconvert(), py::arg("a"),
        py::arg("b"));
}
