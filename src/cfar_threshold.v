/*
 * Copyright (c) 2026 Lars Nitschke
 * SPDX-License-Identifier: Apache-2.0
 *
 * Shift-add K·V and 19-bit compare → det.
 * K = 2α; detect ⇔ (CUT << 5) > K·V. The <<5 absorbs ×2 and ÷16 — no divider,
 * no truncation. Strict >: equality is NOT a detection (T7).
 */

`default_nettype none

module cfar_threshold (
    input  wire [7:0]  cut,
    input  wire [11:0] V,
    input  wire [2:0]  alpha_sel,
    output wire        det
);

  // Widen BEFORE shifting — bare V<<n stays 12 bits and wraps (Verilog footgun).
  wire [18:0] V19 = {7'b0, V};

  // At most four shift-add terms per K. 19 bits: max 120 × 4080 = 489_600.
  reg [18:0] thr;
  always @* begin
    case (alpha_sel)
      3'b000: thr = (V19 << 4) + (V19 << 3) +  V19;             // K = 25
      3'b001: thr = (V19 << 5) + (V19 << 1);                     // K = 34
      3'b010: thr = (V19 << 5) + (V19 << 3) + (V19 << 2);        // K = 44
      3'b011: thr = (V19 << 5) + (V19 << 4) + (V19 << 3);        // K = 56
      3'b100: thr = (V19 << 6) + (V19 << 2) + (V19 << 1);        // K = 70
      3'b101: thr = (V19 << 6) + (V19 << 3) + (V19 << 1);        // K = 74
      3'b110: thr = (V19 << 6) + (V19 << 5);                     // K = 96
      3'b111: thr = (V19 << 6) + (V19 << 5) + (V19 << 4) + (V19 << 3); // K = 120
      default: thr = (V19 << 4) + (V19 << 3) + V19;              // K = 25
    endcase
  end

  // Same footgun on cut: bare cut<<5 is still 8 bits and drops MSBs.
  wire [18:0] cut_shifted = {11'b0, cut} << 5;

  assign det = (cut_shifted > thr);

endmodule

`default_nettype wire
