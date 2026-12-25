# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Keep the ZCU104 preset MIO and DDR settings. The PYNQ image owns PS boot.
set part xczu7ev-ffvc1156-2-e
set board xilinx.com:zcu104:part0:1.1
set ref_mhz 33.333333
set ps_overrides {}
set preset_checks {
    DDRC__SPEED_BIN DDR4_2133P
    UART0__PERIPHERAL__IO {MIO 18 .. 19}
    UART1__PERIPHERAL__IO {MIO 20 .. 21}
}
