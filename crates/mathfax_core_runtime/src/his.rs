//! RFC 8785 (JCS) canonicalization and domain-separated BLAKE3 sealing.
//!
//! Bit-identical to `mathfax_agent/storage/sealing.py`: a sealed digest is BLAKE3(tag_byte || JCS(value)).
//! Object keys are ordered by UTF-16 code units and numbers use ECMAScript `Number.prototype.toString`.

use serde_json::Value;

/// Append the canonical encoding of `value` to `out`.
pub fn write_jcs(value: &Value, out: &mut String) -> Result<(), String> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                out.push_str(&i.to_string());
            } else if let Some(u) = n.as_u64() {
                out.push_str(&u.to_string());
            } else {
                let f = n.as_f64().ok_or_else(|| "unrepresentable number".to_string())?;
                if !f.is_finite() {
                    return Err("JCS cannot encode NaN or Infinity".to_string());
                }
                out.push_str(ryu_js::Buffer::new().format(f));
            }
        }
        Value::String(s) => write_string(s, out)?,
        Value::Array(items) => {
            out.push('[');
            for (i, item) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_jcs(item, out)?;
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
            out.push('{');
            for (i, key) in keys.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_string(key, out)?;
                out.push(':');
                write_jcs(&map[key.as_str()], out)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

fn write_string(s: &str, out: &mut String) -> Result<(), String> {
    let quoted = serde_json::to_string(s).map_err(|e| e.to_string())?;
    out.push_str(&quoted);
    Ok(())
}

pub fn canonical_jcs(value: &Value) -> Result<String, String> {
    let mut out = String::new();
    write_jcs(value, &mut out)?;
    Ok(out)
}

pub fn seal_bytes(tag: u8, payload: &[u8]) -> String {
    let mut hasher = blake3::Hasher::new();
    hasher.update(&[tag]);
    hasher.update(payload);
    hasher.finalize().to_hex().to_string()
}

pub fn seal_jcs(tag: u8, value: &Value) -> Result<String, String> {
    Ok(seal_bytes(tag, canonical_jcs(value)?.as_bytes()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn jcs_sorts_by_utf16_and_formats_like_ecmascript() {
        let v = json!({"\u{20ac}": 1, "\r": 2, "1": 1e21, "a": [1.5, -0.0, 100.0]});
        assert_eq!(canonical_jcs(&v).unwrap(), "{\"\\r\":2,\"1\":1e+21,\"a\":[1.5,0,100],\"\u{20ac}\":1}");
    }

    #[test]
    fn seal_is_domain_separated() {
        let v = json!({"x": 1});
        assert_ne!(seal_jcs(0x01, &v).unwrap(), seal_jcs(0x02, &v).unwrap());
    }
}
