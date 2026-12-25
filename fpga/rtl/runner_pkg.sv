// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Source for the PS header and block design address map.
package runner_pkg;
  localparam int unsigned PL_BASE          = 'ha4000000;
  localparam int unsigned PL_RANGE         = 'h00400000;
  localparam int unsigned IMEM_OFFSET      = 'h00100000;
  localparam int unsigned DMEM_OFFSET      = 'h00200000;
  localparam int unsigned LOG_OFFSET       = 'h00010000;
  localparam int unsigned LOG_SIZE_BYTES   = 4096;
  localparam int unsigned IMEM_BASE_ADDR   = 'h00010000;
  localparam int unsigned DMEM_BASE_ADDR   = 'h00050000;
  localparam int unsigned BOOT_PC          = 'h00010180;
  localparam int unsigned SERIAL_ADDR      = 'h20000000;
  localparam int unsigned EXIT_ADDR        = 'h20000100;
  localparam int unsigned RUNNER_ID        = 'h4c454e35;
  localparam int unsigned RUNNER_VERSION   = 1;
  localparam int unsigned RAM_IMPL         = 'h112;
  localparam int unsigned REG_ID           = 0;
  localparam int unsigned REG_VERSION      = 4;
  localparam int unsigned REG_IMEM_SIZE    = 8;
  localparam int unsigned REG_DMEM_SIZE    = 12;
  localparam int unsigned REG_LOG_SIZE     = 16;
  localparam int unsigned REG_BOOT_PC      = 20;
  localparam int unsigned REG_FREQ_MHZ     = 24;
  localparam int unsigned REG_LATENCY      = 28;
  localparam int unsigned REG_CMD          = 32;
  localparam int unsigned REG_STATUS       = 36;
  localparam int unsigned REG_EXIT         = 40;
  localparam int unsigned REG_COUNT        = 44;
  localparam int unsigned REG_FAULT        = 48;
  localparam int unsigned REG_SESSION      = 52;
  localparam int unsigned REG_RUNS         = 56;
  localparam int unsigned REG_IMEM_BASE    = 60;
  localparam int unsigned REG_DMEM_BASE    = 64;
  localparam int unsigned REG_IMPL         = 68;
  localparam int unsigned STATUS_READY     = 1;
  localparam int unsigned STATUS_RUNNING   = 2;
  localparam int unsigned STATUS_DONE      = 4;
  localparam int unsigned STATUS_ERROR     = 8;
  localparam int unsigned STATUS_OVERFLOW  = 16;
  localparam int unsigned STATUS_ABORTED   = 32;
  localparam int unsigned CMD_CLEAR        = 1;
  localparam int unsigned CMD_START        = 2;
  localparam int unsigned CMD_ABORT        = 4;
endpackage
