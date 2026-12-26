//! Exact verification of a Farkas infeasibility ray for {x : A x <= b}: y >= 0, y^T A = 0, y^T b < 0.

use crate::certificates::Q;
use num_traits::{Signed, Zero};

pub fn verify_farkas(a: &[Vec<Q>], b: &[Q], y: &[Q]) -> Result<Q, String> {
    if a.len() != b.len() || y.len() != b.len() {
        return Err("dimension mismatch".to_string());
    }
    let n = a.first().map_or(0, |r| r.len());
    if a.iter().any(|r| r.len() != n) {
        return Err("ragged constraint matrix".to_string());
    }
    if y.iter().any(|v| v.is_negative()) {
        return Err("negative multiplier".to_string());
    }
    for j in 0..n {
        let mut col = Q::zero();
        for (row, yi) in a.iter().zip(y) {
            col += &row[j] * yi;
        }
        if !col.is_zero() {
            return Err(format!("y^T A is nonzero in column {j}"));
        }
    }
    let mut dot = Q::zero();
    for (bi, yi) in b.iter().zip(y) {
        dot += bi * yi;
    }
    if !dot.is_negative() {
        return Err("y^T b is not strictly negative".to_string());
    }
    Ok(dot)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::certificates::q_int;

    #[test]
    fn accepts_exact_ray_and_rejects_near_miss() {
        let a = vec![vec![q_int(1), q_int(1)], vec![q_int(-1), q_int(0)], vec![q_int(0), q_int(-1)]];
        let b = vec![q_int(1), q_int(-1), q_int(-1)];
        let y = vec![q_int(1), q_int(1), q_int(1)];
        assert_eq!(verify_farkas(&a, &b, &y).unwrap(), q_int(-1));
        let bad = vec![q_int(1), q_int(1), q_int(2)];
        assert!(verify_farkas(&a, &b, &bad).is_err());
    }
}
