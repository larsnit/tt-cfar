# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

# Placeholder smoke test for CI — superseded by the Phase 3 T1–T8 suite.

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, ReadOnly


def _valid(uo_out) -> int:
    return (int(uo_out) >> 1) & 1


@cocotb.test()
async def test_project(dut):
    dut._log.info("Start CFAR smoke test")

    # Same period as the template example (10 us → 100 kHz)
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    dut.rst_n.value = 1

    # No sop → armed stays 0 → valid stays low; all-zero window → uo_out == 0
    for _ in range(30):
        await RisingEdge(dut.clk)
        dut.ui_in.value = 0
        dut.uio_in.value = 0
        await ReadOnly()
        assert int(dut.uo_out.value) == 0

    # sop for one cycle with first sample; mode=000, alpha_sel=000
    await RisingEdge(dut.clk)
    dut.ui_in.value = 100
    dut.uio_in.value = 1 << 6

    await RisingEdge(dut.clk)
    await ReadOnly()
    # cycle 0 after sop capture

    # 25 further samples of 100; valid low on cycles 2–21, high from 22
    for cycle in range(1, 26):
        await RisingEdge(dut.clk)
        dut.ui_in.value = 100
        dut.uio_in.value = 0
        await ReadOnly()
        v = _valid(dut.uo_out.value)
        if 2 <= cycle <= 21:
            assert v == 0, f"valid should be 0 at cycle {cycle}, got {v}"
        if cycle >= 22:
            assert v == 1, f"valid should be 1 at cycle {cycle}, got {v}"

    dut._log.info("CFAR smoke test passed")
