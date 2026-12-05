/*
 *  SPDX-License-Identifier: LGPL-2.1-or-later
 *
 *  Xiegu X6100 LVGL GUI
 *
 *  CW receiver: element timer.
 */

#include "element_timer.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>

namespace cw {

namespace {

/* Boundaries in dots: dit/dah at 2, element/character gap at 1.7 (a bit short,
 * so two letters are not run together), character/word gap at 5 */
constexpr float DAH_K  = 2.0f;
constexpr float CHAR_K = 1.7f;
constexpr float WORD_K = 5.0f;

/* Each entry is spread over +-4 slots (a triangle), so a mark and a gap of the
 * same length still meet when the step grid puts them a slot apart */
constexpr int   SPREAD = 4;

/* Peaks lower than 8% of the highest are tails of the spread, not clusters */
constexpr float MIN_PEAK = 0.08f;
constexpr float RELOCK_PEAK = 0.25f;
/* The next cluster (a dah or a character gap, ~3 dots) starts at 1.7x the first */
constexpr float NEXT_CLUSTER = 1.7f;
/* With no next cluster, the dot cluster ends at 2.2x its peak */
constexpr float CLUSTER_END = 2.2f;

/* A dot estimate more than 25% off is a new speed: taken after 3 in a row, and
 * then the histogram starts over, so two speeds are not averaged */
constexpr float NEW_SPEED = 0.25f;
constexpr int   CONFIRM   = 3;
/* ... each by an element of its own: one within 40% of the new dot (a dot or an
 * element gap of the new speed). One short blip stays in the histogram and gave
 * the same low estimate at three closes in a row, the dit and gaps around it:
 * the speed went to 50 WPM on it, and 20 WPM dits came out dahs ("T TTT T") */
constexpr float OWN_K     = 0.4f;
/* ... but only once the histogram holds 8 entries: right after starting over
 * the first dah alone looks like a new speed, and the estimate would swing
 * between the two forever */
constexpr int   MIN_ENTRIES = 8;
constexpr float DOT_GAIN = 0.3f;   /* smoothing of the dot length */

/* A lone mark is a letter only if it lasts 0.7 dots; longer than 8 dots it is
 * a carrier (a birdie, someone tuning), never a letter */
constexpr float LONE_MIN  = 0.7f;
constexpr float CARRIER_K = 8.0f;

/* Character gaps needed before they may move the word boundary */
constexpr int   GAPS_MIN = 8;
constexpr float FARNS_K  = 5.0f / 3.0f;
constexpr float FARNS_MAX_MS = 3000.0f;   /* 5 WPM Farnsworth needs 2.5 s */

/* A text's first elements, held (hold): their speed taken only from this many learnable ones and two marks or more */
constexpr int   FRESH_LEARNED = 4;
/* A fresh text's element far from every boundary at the speed held (under PLAIN_LO of it or over PLAIN_HI) is plain:
 * sent at once, not held; PLAIN_RUN plain ones in a row and the text holds nothing more */
constexpr float PLAIN_LO  = 0.75f;
constexpr float PLAIN_HI  = 1.3f;
constexpr int   PLAIN_RUN = 4;
constexpr float PLAIN_MARK_MAX = 2.5f;   /* a decoder at 46 WPM read a 15 WPM 'VVV' as 'TTT TTMV': its dits 6 dots */
constexpr float FRESH_DIT_SPREAD = 1.6f;   /* the held dits' longest over their shortest, at most */
constexpr float FRESH_GAP_SPREAD = 2.0f;   /* and their element gaps, each within this of their median (the first,
                                             * given again by a rewind, came out 150 ms among 71-104) */

/* End of text: no mark after 5 character gaps (at least 200 ms, and never
 * before the word boundary) */
constexpr float END_K      = 5.0f;
constexpr float END_MIN_MS = 200.0f;
/* ... and while a fresh text's held elements cannot be timed yet, at least this: at 45 WPM the end came 227 ms into a
 * gap, inside a 12 WPM station's character gap (300 ms), and each of its characters was a text of its own, too short
 * to time (hold) */
constexpr float END_FRESH_MS = 600.0f;

} // namespace

void ElementTimer::retime() {
    dah_from_  = DAH_K * dot_ms_;
    char_from_ = CHAR_K * dot_ms_;
    word_from_ = WORD_K * dot_ms_;

    /* Farnsworth: characters at speed, the gaps stretched (the ARRL sends 10 WPM
     * as 18 WPM characters with 9-dot character gaps and 22-dot word gaps). With
     * character gaps over 4 dots the word boundary moves up with them: 5/3 of
     * (gap - 1 dot) sits between the two, and is 5 dots at 4 dots. */
    if (gaps_n_ >= GAPS_MIN) {
        std::array<float, 16> g = gaps_;
        auto mid = g.begin() + gaps_n_ / 2;
        std::nth_element(g.begin(), mid, g.begin() + gaps_n_);
        word_from_ = std::max(word_from_, std::min(FARNS_K * (*mid - dot_ms_), FARNS_MAX_MS));
    }
}

/* A new speed must also be what the histogram shows without its small peaks:
 * a few fragments of marks broken up by a fade make a small peak low down,
 * and the speed would jump to it */
bool ElementTimer::backed(float ms) const {
    float strict = dot_estimate(RELOCK_PEAK);

    return strict >= 0.0f && std::fabs(std::clamp(strict, DOT_MIN_MS, dot_max_) - ms) <= NEW_SPEED * ms;
}

void ElementTimer::set_dot(float ms, float entry_ms) {
    if (std::fabs(ms - dot_ms_) <= NEW_SPEED * dot_ms_) {
        dot_ms_   = std::clamp(dot_ms_ + DOT_GAIN * (ms - dot_ms_), DOT_MIN_MS, dot_max_);
        new_dot_  = -1.0f;
        new_seen_ = 0;
    } else if (hist_n_ < MIN_ENTRIES) {
        new_dot_  = -1.0f;
        new_seen_ = 0;
        return;
    } else if (!backed(ms)) {
        new_dot_  = -1.0f;
        new_seen_ = 0;
        return;
    } else {
        bool again = new_seen_ > 0 && std::fabs(ms - new_dot_) <= NEW_SPEED * new_dot_;
        bool own   = std::fabs(entry_ms - ms) <= OWN_K * ms;
        new_dot_   = ms;
        new_seen_  = !own ? (again ? new_seen_ : 0) : again ? new_seen_ + 1 : 1;
        if (new_seen_ >= CONFIRM) {
            hist_.fill(0.0f);
            hist_n_   = 0;
            gaps_n_   = 0;
            dot_ms_   = ms;
            new_dot_  = -1.0f;
            new_seen_ = 0;
        }
    }
    retime();
}

void ElementTimer::expect(float wpm) {
    float ms = std::clamp(static_cast<float>(PARIS_MS) / wpm, DOT_MIN_MS, dot_max_);

    flush();            /* the speed is known from here: nothing held for it to be found (what was, at its own) */

    if (std::fabs(ms - dot_ms_) <= NEW_SPEED * dot_ms_)
        return;
    hist_.fill(0.0f);
    hist_n_   = 0;
    gaps_n_   = 0;
    dot_ms_   = ms;
    new_dot_  = -1.0f;
    new_seen_ = 0;
    retime();
}

void ElementTimer::trainer_range(bool on) {
    dot_max_ = on ? TRAINER_DOT_MAX_MS : DOT_MAX_MS;
    if (dot_ms_ > dot_max_) {
        dot_ms_   = dot_max_;
        new_dot_  = -1.0f;
        new_seen_ = 0;
        retime();
    }
}

namespace {

/* One entry of ms into a histogram, spread over +-SPREAD slots (a triangle) adding exactly 1. False: out of range */
bool spread(std::array<float, SLOTS> &hist, float ms) {
    if (ms <= 0.0f)
        return false;
    int mid = static_cast<int>(std::lround(ms / SLOT_MS));
    if (mid < 0 || mid >= static_cast<int>(SLOTS))
        return false;

    /* Weights of the slots that exist, so each entry adds exactly 1 */
    float total = 0.0f;
    for (int k = -SPREAD; k <= SPREAD; k++) {
        int s = mid + k;
        if (s >= 0 && s < static_cast<int>(SLOTS))
            total += static_cast<float>(SPREAD + 1 - std::abs(k));
    }
    if (total <= 0.0f)
        return false;
    for (int k = -SPREAD; k <= SPREAD; k++) {
        int s = mid + k;
        if (s >= 0 && s < static_cast<int>(SLOTS))
            hist[s] += static_cast<float>(SPREAD + 1 - std::abs(k)) / total;
    }
    return true;
}

float lowest_cluster(const std::array<float, SLOTS> &hist_, float min_frac);

} // namespace

void ElementTimer::learn(float ms) {
    /* Everything ages, even when the new entry falls outside */
    for (float &h : hist_)
        h *= age_;
    if (spread(hist_, ms))
        hist_n_++;
}

float ElementTimer::dot_estimate(float min_frac) const {
    return lowest_cluster(hist_, min_frac);
}

namespace {

/* Centre of mass of the lowest cluster: dots and element gaps (marks come out
 * a little long, gaps as much short) make one cluster whose top alone could
 * sit on either side, the centre does not. The cluster runs from 0 to the
 * lowest point before the next cluster. */
float lowest_cluster(const std::array<float, SLOTS> &hist_, float min_frac) {
    const int n = static_cast<int>(SLOTS);

    float top = *std::max_element(hist_.begin(), hist_.end());
    if (top <= 0.0f)
        return -1.0f;
    float min_peak = min_frac * top;

    auto is_peak = [&](int i) {
        float l = i > 0 ? hist_[i - 1] : 0.0f;
        float r = i + 1 < n ? hist_[i + 1] : 0.0f;
        return hist_[i] >= min_peak && hist_[i] > l && hist_[i] >= r;
    };

    int first = 0;
    while (first < n && !is_peak(first))
        first++;
    if (first == n)
        return -1.0f;
    float first_ms = static_cast<float>(first) * SLOT_MS;

    int next = first + 1;
    while (next < n && !(is_peak(next) && static_cast<float>(next) * SLOT_MS >= NEXT_CLUSTER * first_ms))
        next++;
    if (next == n)
        next = std::min(static_cast<int>(std::lround(CLUSTER_END * first_ms / SLOT_MS)), n - 1);
    if (next <= first)
        next = std::min(first + 1, n - 1);

    int low = first;
    for (int i = first; i <= next; i++)
        if (hist_[i] < hist_[low])
            low = i;

    float mass = 0.0f, moment = 0.0f;
    for (int i = 0; i <= low; i++) {
        mass += hist_[i];
        moment += static_cast<float>(i) * hist_[i];
    }
    if (mass <= 0.0f)
        return -1.0f;
    return (moment / mass) * SLOT_MS;
}

} // namespace

Sym ElementTimer::close(bool mark, float ms, bool learn_it) {
    Sym s;

    if (mark)
        s = ms < dah_from_ ? SYM_DIT : SYM_DAH;
    else if (ms < char_from_)
        s = SYM_ELEM_GAP;
    else
        s = ms < word_from_ ? SYM_CHAR_GAP : SYM_WORD_GAP;

    if (learn_it) {
        if (!mark && ms >= char_from_) {
            gaps_[gaps_pos_] = ms;
            gaps_pos_        = (gaps_pos_ + 1) % static_cast<int>(gaps_.size());
            gaps_n_          = std::min(gaps_n_ + 1, static_cast<int>(gaps_.size()));
        }
        learn(ms);
        float dot = dot_estimate(MIN_PEAK);
        if (dot >= 0.0f)
            set_dot(std::clamp(dot, DOT_MIN_MS, dot_max_), ms);
    }
    return s;
}

void ElementTimer::put(Sym s) {
    if (s == SYM_NONE || q_n_ >= static_cast<int>(q_.size()))
        return;
    q_[(q_head_ + q_n_) % static_cast<int>(q_.size())] = s;
    q_n_++;
}

/*
 * A text's first elements (fresh_, from its first key down) are held, not classified at the speed of whatever came
 * before: a station that starts after a quiet keys at its own speed, and the timer takes a new one only after
 * MIN_ENTRIES elements and CONFIRM estimates of it (set_dot), so up to then the old speed classified them. The X6200's
 * 15 WPM 'VVV TEST' reaches the X6100 with 64 ms dots and 104 ms element gaps: from a decoder at 20 WPM (a character
 * gap from 102 ms) its first V came out 'EEET', and the bench's recordings of the X6200's CW on the X6100 began
 * 'EEETVV', 'EUVV', 'UVV' (cw-text, 2026-11-25); the CW Trainer's answers after a quiet the same. Held, they are timed
 * together (flush) once FRESH_MAX are in, a gap reaches the word boundary and they can be timed (fresh_unit), or the
 * text ends. A station slower than the speed held has its character gaps over that speed's word boundary: flushed at
 * the first of them, its first character alone was held, too few to time, and the text went on at the old speed. The
 * X6200's decoder at some 45 WPM read the X6100's 20 WPM 'TEST TEST' (dits 78 ms, character gaps 160) as
 * 'T T TTT T T TTT T' (orch cwp-dec-snr, cwp-key-train, 2026-12-05)
 */
bool ElementTimer::plain(bool mark, float ms) const {
    if (mark)   /* a mark of more than PLAIN_MARK_MAX dah boundaries (5 dots) is no element at the speed held */
        return ms < PLAIN_LO * dah_from_ || (ms > PLAIN_HI * dah_from_ && ms < PLAIN_MARK_MAX * dah_from_);
    if (ms < PLAIN_LO * char_from_)
        return true;
    if (ms <= PLAIN_HI * char_from_)
        return false;
    return ms < PLAIN_LO * word_from_ || ms > PLAIN_HI * word_from_;
}

void ElementTimer::hold(bool mark, float ms, bool learn_it, bool own) {
    /* Held only from the first element the speed held cannot tell (near the dit/dah, the character or the word
     * boundary): a text that keys at that speed, or our own keying, goes out as it comes. Held, an answer's
     * characters after a pause came too late for the CW Trainer, which ends an answer some time after its last
     * character (its "Calls, a pause after the first character" cases, 12 WPM) */
    if (fresh_ && buf_n_ == 0 && (own || plain(mark, ms))) {
        put(close(mark, ms, learn_it));
        if (++plain_n_ >= PLAIN_RUN)
            fresh_ = false;
        return;
    }
    if (!fresh_) {
        put(close(mark, ms, learn_it));
        return;
    }
    buf_[buf_n_++] = {mark, ms, learn_it, own};
    if (buf_n_ >= FRESH_MAX || (!mark && ms >= word_from_ && fresh_unit() > 0.0f))
        flush();
}

/*
 * The held elements' own speed, from their dits and element gaps: keying comes out weighted (the X6100's factory base
 * on the X6200: dits 78 ms, element gaps 41 at 20 WPM; the X6200's on the X6100: 64 and 104 at 15 WPM), so a dit alone
 * or a gap alone is off by the weight, and the lowest cluster of all the lengths held (dot_estimate's way, which needs
 * many) can be the gaps alone: the X6100's 'VVV' came out 'TTTT' from it. The dit plus the element gap is two units
 * whatever the weight: the unit is their mean. Dits and dahs told apart by their own lengths (a dah at least twice the
 * shortest mark: the geometric mean between), element gaps those under the mean of a dit and a dah. Taken only when
 * all of it holds (two dits and a dah seen, the dits within FRESH_DIT_SPREAD, two element gaps or more each within
 * FRESH_GAP_SPREAD of their median, the dah 2.2-4.5 units, and they are a station's:
 * FRESH_LEARNED learnable, not our own keying nor a turn) and it is more than NEW_SPEED from the speed held: then at
 * once, the histogram started over, as expect() does. Then each is classified and learned in order, as it would have
 * been
 */
namespace {

float median(float *v, int n) {
    std::sort(v, v + n);
    return n % 2 ? v[n / 2] : 0.5f * (v[n / 2 - 1] + v[n / 2]);
}

} // namespace

/* The held elements' unit (the dot, ms), or -1 while they cannot be timed */
float ElementTimer::fresh_unit() const {
    std::array<float, FRESH_MAX> marks{}, gaps{};
    int nm = 0, ng = 0, learnable = 0;

    for (int i = 0; i < buf_n_; i++) {
        const Raw &r = buf_[i];

        if (r.own)          /* our own keying: its speed is known (expect), not a station's */
            continue;
        learnable++;        /* a station's, learned or not (a rewind gives the first ones again: unlearned) */
        if (r.mark)
            marks[nm++] = r.ms;
        else        /* a character or word gap held too (a slower station's): the cut below leaves it out */
            gaps[ng++] = r.ms;
    }
    float unit = -1.0f;
    if (learnable >= FRESH_LEARNED && nm >= 2 && ng >= 2) {
        float lo = *std::min_element(marks.begin(), marks.begin() + nm);
        float hi = *std::max_element(marks.begin(), marks.begin() + nm);

        if (hi >= 2.0f * lo) {
            float cut = std::sqrt(lo * hi);
            std::array<float, FRESH_MAX> dits{}, dahs{}, elems{};
            int nd = 0, nh = 0, ne = 0;

            for (int i = 0; i < nm; i++)
                (marks[i] < cut ? dits[nd++] : dahs[nh++]) = marks[i];
            float dit = median(dits.data(), nd), dah = median(dahs.data(), nh);
            for (int i = 0; i < ng; i++)
                if (gaps[i] < 0.5f * (dit + dah))
                    elems[ne++] = gaps[i];
            /* a station's keying, not the noise's after it (the lock still on the station, its blips learnable): its
             * dits alike within DIT_SPREAD, its element gaps within GAP_SPREAD */
            float gap   = ne ? median(elems.data(), ne) : 0.0f;    /* (sorted: dits too, by their median) */
            bool  alike = nd >= 2 && ne >= 2 && elems[0] > 0.0f && dits[nd - 1] <= FRESH_DIT_SPREAD * dits[0] &&
                         elems[ne - 1] <= FRESH_GAP_SPREAD * gap && elems[0] * FRESH_GAP_SPREAD >= gap;
            if (alike) {
                float u = 0.5f * (dit + gap);
                if (u > 0.0f && dah >= 2.2f * u && dah <= 4.5f * u)
                    unit = u;
            }
        }
    }
    return unit;
}

void ElementTimer::flush() {
    if (!fresh_)
        return;
    fresh_ = false;

    float unit = fresh_unit();
    if (unit > 0.0f) {
        unit = std::clamp(unit, DOT_MIN_MS, dot_max_);
        if (std::fabs(unit - dot_ms_) > NEW_SPEED * dot_ms_) {
            hist_.fill(0.0f);
            hist_n_   = 0;
            gaps_n_   = 0;
            dot_ms_   = unit;
            new_dot_  = -1.0f;
            new_seen_ = 0;
            retime();
        }
    }
    for (int i = 0; i < buf_n_; i++)
        put(close(buf_[i].mark, buf_[i].ms, buf_[i].learn));
    buf_n_ = 0;
}

Sym ElementTimer::step(int dir, float back_ms, bool strong) {
    if (dir == 0) {
        run_ms_ += static_cast<float>(STEP_MS);
    } else {
        /* The crossing was back_ms before this step: that much belongs to the
         * new mark or gap, not to the one closing */
        run_ms_ = std::max(run_ms_ - back_ms, 0.0f);

        if (dir > 0 && held_) {
            held_ = false;
            if (held_strong_) {
                /* More keying after the held mark: it was a real one */
                hold(true, held_ms_, held_learn_, held_own_);
                hold(false, run_ms_, !unsure_, own_);
                first_ = false;
            }
            /* else too weak to open a text: dropped, the new mark is the first */
        } else if (dir < 0 && run_ms_ > CARRIER_K * dot_ms_) {
            first_ = true;     /* a carrier, not keying */
        } else if (dir < 0 && first_) {
            held_        = true;
            held_ms_     = run_ms_;
            held_learn_  = !unsure_;
            held_own_    = own_;
            held_strong_ = strong;
        } else if (down_ || !ended_) {
            /* (a gap whose end of text was already sent is not closed again) */
            bool  mark = down_;
            float ms   = run_ms_;

            hold(mark, ms, !unsure_, own_);
            if (dir > 0)
                first_ = !mark && ms >= word_from_;   /* a word gap (at the speed the hold may have found) */
        } else {
            first_ = true;     /* after the end of a text */
        }

        unsure_ = false;
        own_    = false;
        down_   = dir > 0;
        run_ms_ = static_cast<float>(STEP_MS) + back_ms;
        if (down_) {
            if (ended_) {      /* a new text: its first elements held (hold) */
                fresh_   = true;
                buf_n_   = 0;
                plain_n_ = 0;
            }
            ended_ = false;
        }
    }

    /* The held mark stayed alone for a word gap: a one-element word if it is
     * long enough at this speed, else a blip. Never learned: blips would pull
     * the speed up, and then more blips would pass. */
    if (held_ && run_ms_ >= word_from_) {
        held_ = false;
        if (held_strong_ && held_ms_ >= LONE_MIN * dot_ms_) {
            /* a fresh text's: held with what follows when the speed held cannot tell it (hold), as the first T of a
             * slower station's 'TEST' with its character gap over the word boundary (2026-12-05) */
            if (fresh_)
                hold(true, held_ms_, false, held_own_);   /* after what is held, in order */
            else
                put(close(true, held_ms_, false));
        }
    }

    /* No mark after a long gap: end of the text, sent once so the last
     * character comes out */
    if (!down_ && !ended_ && run_ms_ >= std::max({END_K * char_from_, END_MIN_MS, word_from_}) &&
        (run_ms_ >= END_FRESH_MS || !fresh_ || buf_n_ == 0 || fresh_unit() > 0.0f)) {
        ended_  = true;
        run_ms_ = 0.0f;
        flush();
        put(SYM_WORD_GAP);
    }

    /* One symbol a step, in order */
    if (q_n_ == 0)
        return SYM_NONE;
    Sym out = q_[q_head_];
    q_head_ = (q_head_ + 1) % static_cast<int>(q_.size());
    q_n_--;
    return out;
}

} // namespace cw
