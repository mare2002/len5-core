# Keep the single-precision bits intact and NaN-box them explicitly on RV64D.
# The original LEN5 TC_SRAM simulation produces NaNs from minver's FLW path.
# GCC reserves t6 throughout this image. LTO may pass the include twice.
.ifndef LEN5_MINVER_FLW
.set LEN5_MINVER_FLW, 1
.macro flw dst, addr
    lw t6, \addr
    fmv.w.x \dst, t6
.endm
.endif
