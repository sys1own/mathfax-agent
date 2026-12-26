//! Float SDP proposal via Clarabel.rs (`PSDTriangleConeT`). Its output is a TIER_3 heuristic only:
//! nothing here certifies anything, `sos_rational` must re-derive an exact certificate.

use clarabel::algebra::CscMatrix;
use clarabel::solver::{
    DefaultSettingsBuilder, DefaultSolver, IPSolver, NonnegativeConeT, PSDTriangleConeT, SolverStatus,
    SupportedConeT, ZeroConeT,
};

/// max t  s.t.  E x = f,  S_k(x) - t I >= 0 (PSD), t <= 1.
/// `x` holds the upper-triangular (column-major) entries of every block followed by the free unknowns.
pub struct MarginProblem<'a> {
    pub equalities: &'a [Vec<f64>],
    pub rhs: &'a [f64],
    pub block_sizes: &'a [usize],
    pub n_unknowns: usize,
}

pub struct MarginSolution {
    pub x: Vec<f64>,
    pub margin: f64,
    pub status: String,
    /// True when the float solver reports success with a margin that is non-negative up to its tolerance.
    pub float_feasible: bool,
}

pub fn solve_max_margin(p: &MarginProblem) -> Result<MarginSolution, String> {
    let nvar = p.n_unknowns + 1;
    let t = p.n_unknowns;
    let mut rows_i: Vec<usize> = Vec::new();
    let mut cols_j: Vec<usize> = Vec::new();
    let mut vals: Vec<f64> = Vec::new();
    let mut b: Vec<f64> = Vec::new();
    let mut row = 0;
    for (eq, rhs) in p.equalities.iter().zip(p.rhs) {
        for (j, v) in eq.iter().enumerate() {
            if *v != 0.0 {
                rows_i.push(row);
                cols_j.push(j);
                vals.push(*v);
            }
        }
        b.push(*rhs);
        row += 1;
    }
    let n_eq = row;
    // t <= 1
    rows_i.push(row);
    cols_j.push(t);
    vals.push(1.0);
    b.push(1.0);
    row += 1;
    let mut cones: Vec<SupportedConeT<f64>> = vec![ZeroConeT(n_eq), NonnegativeConeT(1)];
    let mut offset = 0;
    for &k in p.block_sizes {
        let mut idx = offset;
        for col in 0..k {
            for r in 0..=col {
                let scale = if r == col { 1.0 } else { std::f64::consts::SQRT_2 };
                rows_i.push(row);
                cols_j.push(idx);
                vals.push(-scale);
                if r == col {
                    rows_i.push(row);
                    cols_j.push(t);
                    vals.push(1.0);
                }
                b.push(0.0);
                row += 1;
                idx += 1;
            }
        }
        offset = idx;
        cones.push(PSDTriangleConeT(k));
    }
    let a = CscMatrix::new_from_triplets(row, nvar, rows_i, cols_j, vals);
    let p_mat = CscMatrix::zeros((nvar, nvar));
    let mut q = vec![0.0; nvar];
    q[t] = -1.0;
    let settings = DefaultSettingsBuilder::default()
        .verbose(false)
        .max_iter(200)
        .time_limit(20.0)
        .build()
        .map_err(|e| e.to_string())?;
    let mut solver = DefaultSolver::new(&p_mat, &q, &a, &b, &cones, settings).map_err(|e| format!("{e:?}"))?;
    solver.solve();
    let sol = &solver.solution;
    let margin = sol.x.get(t).copied().unwrap_or(f64::NAN);
    let solved = matches!(sol.status, SolverStatus::Solved | SolverStatus::AlmostSolved);
    Ok(MarginSolution {
        x: sol.x[..p.n_unknowns].to_vec(),
        margin,
        status: format!("{:?}", sol.status),
        float_feasible: solved && margin > -1e-6,
    })
}
