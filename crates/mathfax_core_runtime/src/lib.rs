//! Exact verification runtime for mathfax-agent (Layer 2 compiled core).

pub mod certificates;
pub mod clarabel_sdp;
pub mod farkas_exact;
pub mod his;
pub mod krawczyk;
pub mod sos_rational;

use certificates::{fmt_q, parse_q, Poly, Q};
use serde_json::{json, Value};

fn q_list(v: &Value) -> Result<Vec<Q>, String> {
    v.as_array()
        .ok_or("expected a list of rationals")?
        .iter()
        .map(|x| parse_q(x.as_str().ok_or("rational must be a string")?))
        .collect()
}

fn poly_list(v: &Value, nvars: usize) -> Result<Vec<Poly>, String> {
    v.as_array().ok_or("expected a list of polynomials")?.iter().map(|p| Poly::from_json(p, nvars)).collect()
}

/// Dispatch one JSON request. Used by the `mathfax_core_cli` binary.
pub fn handle(command: &str, req: &Value) -> Result<Value, String> {
    let nvars = req["nvars"].as_u64().unwrap_or(0) as usize;
    if nvars > 16 {
        return Err("too many variables".to_string());
    }
    match command {
        "seal" => {
            let tag = req["tag"].as_u64().filter(|t| *t <= 255).ok_or("bad tag")? as u8;
            let jcs = his::canonical_jcs(&req["value"])?;
            Ok(json!({"jcs": jcs, "digest": his::seal_bytes(tag, jcs.as_bytes())}))
        }
        "farkas_verify" => {
            let a = req["a"].as_array().ok_or("missing a")?.iter().map(q_list).collect::<Result<Vec<_>, _>>()?;
            let (b, y) = (q_list(&req["b"])?, q_list(&req["y"])?);
            Ok(match farkas_exact::verify_farkas(&a, &b, &y) {
                Ok(dot) => json!({"verified": true, "rhs_dot": fmt_q(&dot)}),
                Err(e) => json!({"verified": false, "reason": e}),
            })
        }
        "sos_solve" => {
            let degree = req["degree"].as_u64().filter(|d| *d <= 12).ok_or("degree must be <= 12")? as u32;
            let size = certificates::monomials(nvars, degree / 2).len();
            if size > 60 {
                return Ok(json!({"status": "INFEASIBLE_RELAXATION", "reason": "Gram basis exceeds the size cap"}));
            }
            let problem = sos_rational::SosProblem {
                nvars,
                target: Poly::from_json(&req["target"], nvars)?,
                inequalities: poly_list(&req["inequalities"], nvars)?,
                equalities: poly_list(&req["equalities"], nvars)?,
                degree,
                zeros: sos_rational::parse_zeros(&req["zeros"], nvars)?,
            };
            sos_rational::solve_sos(&problem)
        }
        "sos_verify" => {
            let target = Poly::from_json(&req["target"], nvars)?;
            let eqs = poly_list(&req["equalities"], nvars)?;
            let lambdas = poly_list(&req["multipliers"], nvars)?;
            let mut blocks = Vec::new();
            for b in req["blocks"].as_array().ok_or("missing blocks")? {
                let weight = Poly::from_json(&b["weight"], nvars)?;
                let mut squares = Vec::new();
                for s in b["squares"].as_array().ok_or("missing squares")? {
                    squares.push((parse_q(s["c"].as_str().ok_or("bad weight")?)?, Poly::from_json(&s["poly"], nvars)?));
                }
                blocks.push((weight, squares));
            }
            Ok(match sos_rational::verify_identity(&target, &blocks, &eqs, &lambdas) {
                Ok(()) => json!({"verified": true}),
                Err(e) => json!({"verified": false, "reason": e}),
            })
        }
        "four_squares" => {
            let n = req["n"].as_u64().ok_or("n must be a non-negative integer")?;
            Ok(json!({"squares": sos_rational::four_squares(n)}))
        }
        "nullstellensatz" => {
            let eqs = poly_list(&req["equalities"], nvars)?;
            let max_degree = req["max_degree"].as_u64().unwrap_or(3).min(6) as u32;
            for d in 0..=max_degree {
                if certificates::monomials(nvars, d).len() * eqs.len() > 400 {
                    break;
                }
                if let Some(cofactors) = sos_rational::nullstellensatz(nvars, &eqs, d) {
                    return Ok(json!({"status": "CERTIFIED", "degree": d,
                                     "cofactors": cofactors.iter().map(Poly::to_json).collect::<Vec<_>>()}));
                }
            }
            Ok(json!({"status": "NOT_FOUND", "max_degree": max_degree}))
        }
        "krawczyk" => {
            let system = poly_list(&req["system"], nvars)?;
            let boxx = req["box"]
                .as_array()
                .ok_or("missing box")?
                .iter()
                .map(|iv| {
                    let v = q_list(iv)?;
                    if v.len() != 2 {
                        return Err("box entry must be [lo, hi]".to_string());
                    }
                    Ok((v[0].clone(), v[1].clone()))
                })
                .collect::<Result<Vec<_>, String>>()?;
            let r = krawczyk::krawczyk(&system, &boxx)?;
            Ok(json!({
                "strict_interior": r.strict_interior,
                "excluded": r.excluded,
                "contraction_upper": format!("{:e}", r.contraction_upper),
                "image": r.image.iter().map(|i| json!([format!("{:.17e}", i.lo), format!("{:.17e}", i.hi)])).collect::<Vec<_>>(),
            }))
        }
        _ => Err(format!("unknown command '{command}'")),
    }
}
