// itch_mm_events: replays a NASDAQ ITCH 5.0 file through FastBook and writes, for selected
// symbols, an order-level event stream for the passive market-making backtest
// (scripts/mm_backtest.py, bench/MARKET_MAKING.md).
//
//   itch_mm_events <file.itch> --symbols AAPL,MSFT,... --out <dir>
//
// One 48-byte record per regular-hours (09:30-16:00 ET) message of a tracked symbol that
// executes or removes displayed shares (E, C, X, D, U-old), plus one per add (A, F, U-new)
// that changes the top of book. Every record carries the top of book AFTER the message, so the
// simulator can track exactly how many displayed shares are queued ahead of a hypothetical
// order: those orders' priority timestamps (time of the add, or of the replace) are recorded.
//
// Record layout (little-endian):
//   u64 ts_ns | u64 prio_ts_ns (priority time of the order hit; 0 for kind 0)
//   u32 price (order's price, 1e-4 $) | u32 shares (executed / removed)
//   u32 bid_px | u32 ask_px | u32 bid_qty | u32 ask_qty    (L1 after the message)
//   u8 kind (0 = add that changed L1, 1 = execution, 2 = cancel/delete/replace-out)
//   u8 side (0 bid, 1 ask) | u16 pad | u32 pad                 total 48 bytes
#include "book/book_handler.hpp"
#include "book/fast_book.hpp"
#include <sys/mman.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <array>
#include <cstdio>
#include <cstring>
#include <memory>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

static constexpr uint64_t kOpen = 34200ull * 1000000000ull;
static constexpr uint64_t kClose = 57600ull * 1000000000ull;

struct Rec {
  uint64_t ts, prio; uint32_t px, sh, bp, ap, bq, aq; uint8_t kind, side; uint16_t pad0; uint32_t pad1;
};
static_assert(sizeof(Rec) == 48);
struct OInfo { uint64_t ts; uint32_t px, sh; uint8_t side; };

static std::string trim(std::string_view s) { while (!s.empty() && s.back() == ' ') s.remove_suffix(1); return std::string(s); }

struct H : book::BookHandler<book::FastBook> {
  using Base = book::BookHandler<book::FastBook>;
  std::array<std::string, 65536> nm;
  std::vector<int> idx = std::vector<int>(65536, -1);
  std::vector<std::string> want;
  struct L1 { uint32_t bp = 0, ap = 0; uint64_t bq = 0, aq = 0; };
  std::vector<L1> last;
  std::vector<std::vector<Rec>> buf; std::vector<FILE*> out; std::vector<uint64_t> per_sym;
  std::unordered_map<uint64_t, OInfo> info;
  uint64_t emitted = 0, missing = 0;
  H(book::FastBook& b, std::vector<std::string> w, const std::string& dir) : Base(b), want(std::move(w)), last(want.size()), buf(want.size()), per_sym(want.size(), 0) {
    names = &nm; info.reserve(1 << 22);
    for (auto& s : want) {
      std::string path = dir + "/" + s + ".mm";
      FILE* f = std::fopen(path.c_str(), "wb"); if (!f) { std::perror(path.c_str()); std::exit(1); }
      out.push_back(f);
    }
    for (auto& v : buf) v.reserve(1 << 15);
  }
  ~H() { flush(); for (FILE* f : out) std::fclose(f); }
  void flush() { for (size_t i = 0; i < buf.size(); ++i) flush(i); }
  void flush(size_t i) { if (!buf[i].empty()) std::fwrite(buf[i].data(), sizeof(Rec), buf[i].size(), out[i]); buf[i].clear(); }
  void on_stock_directory(itch::StockDirectory m) {
    Base::on_stock_directory(m);
    std::string s = trim(m.stock());
    for (size_t i = 0; i < want.size(); ++i) if (want[i] == s) idx[m.locate()] = int(i);
  }
  // emit after the book has been updated; kind 0 only if L1 changed
  void emit(uint16_t loc, uint64_t ts, uint8_t kind, uint8_t side, uint32_t px, uint32_t sh, uint64_t prio) {
    int i = idx[loc];
    L1 cur; b.best(loc, book::Bid, cur.bp, cur.bq); b.best(loc, book::Ask, cur.ap, cur.aq);
    L1& p = last[i];
    bool changed = !(cur.bp == p.bp && cur.ap == p.ap && cur.bq == p.bq && cur.aq == p.aq);
    p = cur;
    if (ts < kOpen || ts >= kClose) return;
    if (kind == 0 && !changed) return;
    Rec r{}; r.ts = ts; r.prio = prio; r.px = px; r.sh = sh; r.bp = cur.bp; r.ap = cur.ap;
    r.bq = uint32_t(cur.bq); r.aq = uint32_t(cur.aq); r.kind = kind; r.side = side;
    buf[i].push_back(r); ++emitted; ++per_sym[i];
    if (buf[i].size() == buf[i].capacity()) flush(i);
  }
  void on_add(itch::AddOrder m) {
    Base::on_add(m); uint16_t loc = m.locate(); if (idx[loc] < 0) return;
    uint8_t s = book::side_of(m.side());
    info[m.ref()] = OInfo{m.timestamp_ns(), m.price(), m.shares(), s};
    emit(loc, m.timestamp_ns(), 0, s, m.price(), m.shares(), 0);
  }
  void on_add_mpid(itch::AddOrderMPID m) { on_add(m); }
  void hit(uint16_t loc, uint64_t ref, uint64_t ts, uint32_t sh, uint8_t kind, bool all) {
    auto it = info.find(ref);
    if (it == info.end()) { ++missing; return; }
    OInfo o = it->second;
    uint32_t d = all ? o.sh : (sh < o.sh ? sh : o.sh);
    it->second.sh -= d; if (it->second.sh == 0) info.erase(it);
    emit(loc, ts, kind, o.side, o.px, d, o.ts);
  }
  void on_executed(itch::OrderExecuted m) { Base::on_executed(m); if (idx[m.locate()] >= 0) hit(m.locate(), m.ref(), m.timestamp_ns(), m.shares(), 1, false); }
  void on_executed_price(itch::OrderExecutedWithPrice m) { Base::on_executed_price(m); if (idx[m.locate()] >= 0) hit(m.locate(), m.ref(), m.timestamp_ns(), m.shares(), 1, false); }
  void on_cancel(itch::OrderCancel m) { Base::on_cancel(m); if (idx[m.locate()] >= 0) hit(m.locate(), m.ref(), m.timestamp_ns(), m.shares(), 2, false); }
  void on_delete(itch::OrderDelete m) { Base::on_delete(m); if (idx[m.locate()] >= 0) hit(m.locate(), m.ref(), m.timestamp_ns(), 0, 2, true); }
  void on_replace(itch::OrderReplace m) {
    Base::on_replace(m); uint16_t loc = m.locate(); if (idx[loc] < 0) return;
    auto it = info.find(m.old_ref()); if (it == info.end()) { ++missing; return; }
    uint8_t s = it->second.side;
    hit(loc, m.old_ref(), m.timestamp_ns(), 0, 2, true);           // old order leaves its queue
    info[m.new_ref()] = OInfo{m.timestamp_ns(), m.price(), m.shares(), s};   // new one joins at the back
  }
};

int main(int argc, char** argv) {
  if (argc < 6) { std::fprintf(stderr, "usage: %s file.itch --symbols A,B,... --out dir\n", argv[0]); return 2; }
  const char* outp = nullptr; std::string syms;
  for (int i = 2; i < argc; ++i) {
    if (!std::strcmp(argv[i], "--symbols")) syms = argv[++i];
    else if (!std::strcmp(argv[i], "--out")) outp = argv[++i];
  }
  int fd = open(argv[1], O_RDONLY); if (fd < 0) { std::perror(argv[1]); return 1; }
  struct stat st; fstat(fd, &st);
  auto* p = static_cast<const uint8_t*>(mmap(nullptr, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0));
  if (p == MAP_FAILED) { std::perror("mmap"); return 1; }
  madvise(const_cast<uint8_t*>(p), st.st_size, MADV_SEQUENTIAL);
  auto bk = std::make_unique<book::FastBook>(1u << 23, 25, 512);
  std::vector<std::string> want; { std::stringstream ss(syms); std::string s; while (std::getline(ss, s, ',')) if (!s.empty()) want.push_back(s); }
  auto h = std::make_unique<H>(*bk, want, std::string(outp));
  size_t n = itch::decode_buffer(p, st.st_size, *h);
  h->flush();
  std::fprintf(stderr, "messages=%zu emitted=%llu missing_refs=%llu\n", n, (unsigned long long)h->emitted, (unsigned long long)h->missing);
  for (size_t i = 0; i < want.size(); ++i) std::fprintf(stderr, "  %s %llu\n", want[i].c_str(), (unsigned long long)h->per_sym[i]);
  return 0;
}
