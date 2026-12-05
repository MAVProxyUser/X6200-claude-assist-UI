#pragma once

#include <atomic>
#include <functional>

#include "js8core/decoder_state.hpp"
#include "js8core/engine.hpp"
#include "js8core/protocol/costas.hpp"

namespace js8core {

// Qt-free legacy decoder entry point (moved from JS8.cpp). x6100 patch: cancel,
// when given and set, ends the decode early (checked between submodes, passes
// and candidates): closing the app waited out a whole decode, seconds on the radio.
std::size_t legacy_decode(DecodeState const& state,
                          std::function<void(events::Variant const&)> emit,
                          std::atomic<bool> const* cancel = nullptr);

void legacy_encode(int type,
                   protocol::CostasArray const& costas,
                   char const* message,
                   int* tones);

}  // namespace js8core
