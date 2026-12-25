#!/usr/bin/env bash
# 為已完成的 checkpoint 打 git tag cpNN（spec §25.1）/ tag completed checkpoints cpNN (spec §25.1).
# 每個 tag 指向該 checkpoint PR 的 merge commit / each tag points at the checkpoint PR merge commit.
# 用法 Usage: bash tools/tag_checkpoints.sh && git push origin --tags
set -euo pipefail
git fetch origin main
git tag -f cp00 482c4c777e9564bb092d68a018d8cba0848aced2  # PR #2
git tag -f cp01 de358011d9036b35c8b6907c0e6a73e054cb4b6d  # PR #3
git tag -f cp02 4895d357745541324d67092cecd0f1e064d37bac  # PR #4
git tag -f cp03 b87a657eb39c51919f488a897f106d2f6675419f  # PR #5
git tag -f cp04 fb6d1a57e0ba7d140187d30348d4267af2a73755  # PR #6
git tag -f cp05 445eb72974f23fcb012c8e07fdf54cd53e8615d2  # PR #7
git tag -f cp06 4e2b931409af1183003c1942032384cd7ab576bf  # PR #8
git tag -f cp07 1c2bb040359b71d6afbd3079b17d5098ef4efa0e  # PR #9
git tag -f cp08 990e5332e2fbd66d41f13437bbc74a2ef4c288f6  # PR #10
git tag -f cp09 22aa462c6a0572aebd96dd42c4c025d3c5163389  # PR #11
git tag -f cp10 ba287e082e75a6708da978f9a64777700691a2fc  # PR #12
git tag -f cp11 68744481181db0e0962a71495e37a1bf2dab6daa  # PR #13
git tag -f cp12 88853dacc102f3e567152891ca7d6200f1fef4d4  # PR #14
git tag -f cp13 b8442bf99fbaad3f70524e447b219009e63f4188  # PR #15
git tag -f cp14 d4d11ba2a6f59e8059ec5c798a709ead1c49c1e3  # PR #16
git tag -f cp15 bcb39c94c01266a92d7fcb27ba1058b0dcf7eb22  # PR #17
git tag -f cp16 d5ce68b4b46dd561f84bc30f2784bf3c98caa5c8  # PR #18
git tag -f cp17 ca3e68a10ea00221f4c12a620f778dfeae939c2c  # PR #72（part 2；part 1 是 PR #71 / part 1 is PR #71）
git tag -f cp18 c27569560d9a3e304beac308fca33f22bcdcff58  # PR #73
git tag -f cp19 5dc2361ba5af81558592ffd04e00e20914034d55  # PR #74
