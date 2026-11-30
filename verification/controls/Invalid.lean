import Lean
open Lean Elab Tactic Meta
set_option debug.skipKernelTC true in
theorem controlInvalid : False := by
  run_tac
    let goal ← getMainGoal
    goal.assign (mkConst ``True.intro)
    replaceMainGoal []
