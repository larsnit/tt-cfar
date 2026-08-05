/*
 * Copyright (c) 2026 Lars Nitschke
 * SPDX-License-Identifier: Apache-2.0
 *
 * Sliding window + incremental half-sums.
 * Invariant: S_A == sum(r[0..7]), S_B == sum(r[13..20]) at all times (no sop
 * involved). Incremental sums NEVER self-correct — one wrong update is permanent.
 */

`default_nettype none

module cfar_window (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  sample,
    output wire [7:0]  cut,
    output wire [10:0] S_A,
    output wire [10:0] S_B
);

  // r[0..7]=train A, r[8..9]=guard, r[10]=CUT, r[11..12]=guard, r[13..20]=train B.
  reg [7:0]  r [0:20];
  reg [10:0] S_A_reg, S_B_reg;  // 11 bits: 8 × 255 = 2040
  integer    i;

  assign cut = r[10];
  assign S_A = S_A_reg;
  assign S_B = S_B_reg;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      // Chain and both sums clear together — stripping reset from the 168
      // chain flops is not an available area saving (sums would desync forever).
      S_A_reg <= 11'd0;
      S_B_reg <= 11'd0;
      for (i = 0; i < 21; i = i + 1)
        r[i] <= 8'd0;
    end else begin
      // Widen before add/sub (8-bit ops would truncate). Taps r[7]/r[12] are
      // mid-chain, not endpoints — leaving A / entering B for the next shift.
      S_A_reg <= S_A_reg + {3'b0, sample} - {3'b0, r[7]};
      S_B_reg <= S_B_reg + {3'b0, r[12]} - {3'b0, r[20]};

      // Newest sample → r[0]; shift toward higher indices.
      r[0] <= sample;
      for (i = 20; i > 0; i = i - 1)
        r[i] <= r[i - 1];
    end
  end

endmodule

`default_nettype wire
