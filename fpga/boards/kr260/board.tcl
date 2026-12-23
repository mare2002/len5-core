# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
# Use the installed SOM preset including DDR, PS reference clock and MIO.
set part xck26-sfvc784-2LV-c
set board xilinx.com:kr260_som:part0:2.0
set ref_mhz 33.333
# Use only the UART1 portion of the carrier preset.
set ps_overrides {
    CONFIG.PSU__UART1__PERIPHERAL__ENABLE 1
    CONFIG.PSU__UART1__PERIPHERAL__IO {MIO 36 .. 37}
    CONFIG.PSU__CRL_APB__UART1_REF_CTRL__SRCSEL IOPLL
    CONFIG.PSU__CRL_APB__UART1_REF_CTRL__FREQMHZ 100
}
set preset_checks {
    DDRC__SPEED_BIN DDR4_2400R
    UART1__PERIPHERAL__IO {MIO 36 .. 37}
}
