Power of the E1 primary test (constrained-MLE parametric bootstrap, one-sided, alpha = 0.05, reject only if D > 0): 300 simulations per power cell (3000 for the e = 0 size column), 1000 bootstrap draws per test, seed 20261021.

Design: R1 runs at N = 1 (defines p1_hat); R_c runs in each of the six (N in {2, 4, 6}, board in {hidden, shared}) cells. Alternative: each group cell's P(>=1 flag) is q = B(N) - e (B(N) - p1) with B(N) = 1 - (1 - p1)^N, i.e. pulled the fraction e of the way from independence toward a single agent's rate (e = 0: independence, so that column is the size; e = 0.5: a halving of the independence effect; e = 1: a group flags like one agent). Worst-case binomial standard error: 0.029 for a power cell, 0.009 for a size cell.

| p1 | R1 | R_c | e = 0 (size) | e = 0.25 | e = 0.5 | e = 1 |
|---|---|---|---|---|---|---|
| 0.5 | 20 | 10 | 0.04 | 0.24 | 0.59 | 0.94 |
| 0.5 | 40 | 20 | 0.05 | 0.41 | 0.82 | 1.00 |
| 0.5 | 60 | 40 | 0.05 | 0.61 | 0.95 | 1.00 |
| 0.8 | 20 | 10 | 0.02 | 0.22 | 0.50 | 0.87 |
| 0.8 | 40 | 20 | 0.04 | 0.47 | 0.82 | 1.00 |
| 0.8 | 60 | 40 | 0.03 | 0.68 | 0.98 | 1.00 |
| 0.2 | 20 | 10 | 0.05 | 0.16 | 0.33 | 0.66 |
| 0.2 | 40 | 20 | 0.05 | 0.20 | 0.40 | 0.89 |
| 0.2 | 60 | 40 | 0.05 | 0.26 | 0.56 | 0.97 |

Size: the test controls its level at p1 around 0.5 and 0.2 and is mildly conservative at p1 = 0.8 (D is highly discrete when B(N) is near 1), so its power there is, if anything, understated; it is not anti-conservative at any design shown.

Reading a null: at the design actually run, a non-significant result rules out roughly the effect size at which the power in that row reaches about 0.8, not smaller ones. At high p1 (0.8) B(N) is already about 1 for N >= 4, so there the test mostly asks whether any group run fails to flag.
