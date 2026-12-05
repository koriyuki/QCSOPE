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
#include <deque>
#include <stdexcept>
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
cd permanent_glynn(const CArr &a_in) {
  auto a = a_in.unchecked<2>();
  const py::ssize_t n = a.shape(0);
  if (a.shape(1) != n) throw py::value_error("permanent needs a square matrix / 永久式需要方陣");
  if (n == 0) return cd(1.0, 0.0);
  if (n == 1) return a(0, 0);
  std::vector<cd> row(n);
  for (py::ssize_t j = 0; j < n; ++j) {
    cd s = 0.0;
    for (py::ssize_t i = 0; i < n; ++i) s += a(i, j);
    row[j] = s;
  }
  std::vector<double> delta(n, 1.0);
  auto prod = [&]() {
    cd p = 1.0;
    for (py::ssize_t j = 0; j < n; ++j) p *= row[j];
    return p;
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
    for (py::ssize_t c = 0; c < n; ++c) row[c] += 2.0 * delta[j] * a(j, c);
    sgn = -sgn;
    total += sgn * prod();
  }
  return total / std::ldexp(1.0, int(n - 1));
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
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q < 0 || q >= n) throw py::value_error("qubit index out of range / qubit 索引超出範圍");
  if (k_in.size() != 4) throw py::value_error("K must be 2x2");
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
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q0 < 0 || q0 >= n || q1 < 0 || q1 >= n || q0 == q1)
    throw py::value_error("need two distinct qubits in range / 需要兩個不同且有效的 qubit");
  if (k_in.size() != 16) throw py::value_error("K must be 4x4");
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
  if (psi_in.ndim() != 1) throw py::value_error("psi must be 1-D");
  const py::ssize_t size = psi_in.shape(0);
  const int n = n_qubits(size);
  if (q < 0 || q >= n) throw py::value_error("qubit index out of range / qubit 索引超出範圍");
  if (p_in.size() != 4) throw py::value_error("P must be 2x2");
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
  if (a.ndim() != 2) throw py::value_error(std::string(name) + " must be u64[n, w]");
  if (!(a.flags() & py::array::c_style)) throw py::value_error(std::string(name) + " must be C-contiguous");
}

void frame_cz_layer(UArr x, UArr z, const IArr &pairs_in) {
  check_frame(x, "X");
  check_frame(z, "Z");
  const py::ssize_t n = x.shape(0), w = x.shape(1);
  auto X = x.mutable_unchecked<2>();
  auto Z = z.mutable_unchecked<2>();
  const std::int64_t *p = pairs_in.data();
  const py::ssize_t np_ = pairs_in.size() / 2;
  for (py::ssize_t k = 0; k < np_; ++k) {
    const std::int64_t a = p[2 * k], b = p[2 * k + 1];
    if (a < 0 || b < 0 || a >= n || b >= n) throw py::value_error("pair index out of range");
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
  const py::ssize_t n = x.shape(0), w = x.shape(1);
  if (probs_in.size() != 4 * n) throw py::value_error("probs must be f64[n, 4]");
  if (rand_in.ndim() != 3 || rand_in.shape(0) != n || rand_in.shape(1) != w || rand_in.shape(2) != 4)
    throw py::value_error("rand must be u64[n, w, 4]");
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
  const py::ssize_t ne = edges_in.size() / 2;
  const py::ssize_t nv = boundary_in.size();
  if (erased_in.size() != ne) throw py::value_error("erased must be bool[e]");
  if (syndrome_in.size() != nv) throw py::value_error("syndrome must be bool[v]");
  const std::int64_t *ed = edges_in.data();
  const bool *er = erased_in.data();
  const bool *bnd = boundary_in.data();
  std::vector<char> defect(nv);
  for (py::ssize_t v = 0; v < nv; ++v) defect[v] = syndrome_in.data()[v] && !bnd[v];
  for (py::ssize_t k = 0; k < 2 * ne; ++k)
    if (ed[k] < 0 || ed[k] >= nv) throw py::value_error("edge vertex out of range");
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
  if (!done) throw py::value_error("uf_decode: an odd cluster cannot reach a boundary or partner");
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
  const py::ssize_t d = rho_in.shape(0);
  if (rho_in.ndim() != 2 || rho_in.shape(1) != d || h_in.size() != d * d)
    throw py::value_error("rho and H must be c128[d, d]");
  if (ls_in.size() % (d * d) != 0) throw py::value_error("L must be c128[k, d, d]");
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

}  // namespace

PYBIND11_MODULE(_kernels, m) {
  m.doc() = "QCSOPE C++ kernels (spec §8.6) / QCSOPE C++ 核心 kernel";
  m.def("permanent_glynn", &permanent_glynn, py::arg("a"));
  m.def("sv_apply_1q", &sv_apply_1q, py::arg("psi"), py::arg("q"), py::arg("k"));
  m.def("sv_apply_2q", &sv_apply_2q, py::arg("psi"), py::arg("q0"), py::arg("q1"), py::arg("k"));
  m.def("sv_measure_project", &sv_measure_project, py::arg("psi"), py::arg("q"), py::arg("p"));
  m.def("frame_cz_layer", &frame_cz_layer, py::arg("x"), py::arg("z"), py::arg("pairs"));
  m.def("frame_inject", &frame_inject, py::arg("x"), py::arg("z"), py::arg("e"), py::arg("probs"),
        py::arg("rand"));
  m.def("uf_decode", &uf_decode, py::arg("edges"), py::arg("erased"), py::arg("syndrome"),
        py::arg("boundary"));
  m.def("lindblad_rhs", &lindblad_rhs, py::arg("rho"), py::arg("h"), py::arg("ls"));
}
