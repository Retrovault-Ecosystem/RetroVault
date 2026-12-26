;; SPDX-License-Identifier: 0BSD
;; Test MicroW8's two interpreters. The color uses a mutable global.
;; Its index is intentionally not derivable from the input after release.
(module
  (import "env" "memory" (memory 4 4))
  (global $index (mut i32) (i32.const 0))
  (data (i32.const 98304) "\ff\ff\ff\ff\ff\00\00\ff\00\ff\00\ff\00\00\ff\ff")
  (func (export "upd")
    (if (i32.and (i32.load8_u (i32.const 68))
                 (i32.and (i32.const 16)
                          (i32.xor (i32.load8_u (i32.const 72)) (i32.const 16))))
      (then
        (global.set $index (i32.and (i32.const 3)
                          (i32.add (i32.const 1) (global.get $index))))))
    (i32.store (i32.const 77824)
       (i32.load offset=98304 (i32.shl (global.get $index) (i32.const 2)))))
  (func (export "snd") (param $i i32) (result f32)
    (select (f32.const 0.10) (f32.const -0.10)
       (i32.lt_u (i32.rem_u (local.get $i) (i32.const 200)) (i32.const 100)))))
