import Main
import AuditTargets

-- Bind the submitted results to independently stated, fully qualified targets.
example : AuditTargets.RH := riemannHypothesis
example : AuditTargets.ZetaZerosOnLine := riemannZeta_eq_zero_re
example : AuditTargets.DirichletNonvanishingRightOfHalf := LFunction_ne_zero_of_half_lt_re
example : AuditTargets.DirichletZerosOnLine := LFunction_eq_zero_re
example : AuditTargets.PrimitiveDirichletZerosOnLine := LFunction_eq_zero_re_of_isPrimitive

#check riemannHypothesis
#check riemannZeta_eq_zero_re
#check LFunction_ne_zero_of_half_lt_re
#check LFunction_eq_zero_re
#check LFunction_eq_zero_re_of_isPrimitive

#print axioms riemannHypothesis
#print axioms riemannZeta_eq_zero_re
#print axioms LFunction_ne_zero_of_half_lt_re
#print axioms LFunction_eq_zero_re
#print axioms LFunction_eq_zero_re_of_isPrimitive
