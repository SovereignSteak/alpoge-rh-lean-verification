import Mathlib

namespace AuditTargets

def RH : Prop := _root_.RiemannHypothesis

def ZetaZerosOnLine : Prop :=
  ∀ s : ℂ, _root_.riemannZeta s = 0 →
    (¬∃ n : ℕ, s = -2 * ((n : ℂ) + 1)) → s ≠ 1 → s.re = 1 / 2

def DirichletNonvanishingRightOfHalf : Prop :=
  ∀ (N : ℕ) [NeZero N] (χ : DirichletCharacter ℂ N) (s : ℂ),
    1 / 2 < s.re → (χ ≠ 1 ∨ s ≠ 1) → _root_.DirichletCharacter.LFunction χ s ≠ 0

def DirichletZerosOnLine : Prop :=
  ∀ (N : ℕ) [NeZero N] (χ : DirichletCharacter ℂ N) (s : ℂ),
    0 < s.re → s.re < 1 → _root_.DirichletCharacter.LFunction χ s = 0 → s.re = 1 / 2

def PrimitiveDirichletZerosOnLine : Prop :=
  ∀ (N : ℕ) [NeZero N] (χ : DirichletCharacter ℂ N), χ.IsPrimitive →
    ∀ s : ℂ, 0 < s.re → s.re < 1 →
      _root_.DirichletCharacter.LFunction χ s = 0 → s.re = 1 / 2

end AuditTargets
