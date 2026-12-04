import React, { useEffect, useState } from "react";
import { api } from "../api";

const POLICIES = ["清零重计", "接着原剩余"];

export default function Reheat() {
  const [screen, setScreen] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [delta, setDelta] = useState(8);
  const [tickSec, setTickSec] = useState(1);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");

  const loadAll = async () => {
    try {
      const [s, l] = await Promise.all([api("/同屏"), api("/再热抄本")]);
      setScreen(s);
      setLedger(l);
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  useEffect(() => { loadAll(); }, []);

  const post = async (path, body) => {
    setErr("");
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
      setLast({ path, ...r });
      await loadAll();
      return r;
    } catch (e) {
      setErr(String(e.message || e));
      return null;
    }
  };

  const setMode = (mode) => post("/听法", { mode });
  const press = () => post("/负载/加压", { delta_c: Number(delta) });
  const half = () => post("/负载/半截", { payload: "半15" });
  const tick = () => post("/冷却/滴答", { seconds: Number(tickSec) });
  const control = () => post("/冷却/对照", { payload: "静冷15甲", seconds: 15 });

  const cool = screen?.冷却 || {};
  const ready = screen?.就绪 || {};
  const flip = screen?.翻听核 || {};
  const rows = ledger?.抄本 || [];
  const latest = rows.length ? rows[rows.length - 1] : null;

  return (
    <div>
      <h1>再热 · 同屏</h1>
      <p className="lead">
        冷却、负载、探温、档位、烫迹、烫核旁读同屏。抬温那一刻的剩余秒只按一种听法结算：
        清零重计须回满额，接着原剩余须从旧剩余续滴。急冷标记与风扇只作温度动作旁证，不进听法格。
      </p>
      {err && <div className="err">{err}</div>}
      {ready.红数 > 0 && (
        <div className="err">先红：{ready.红.join("；")}</div>
      )}

      <div className="card" style={{ marginBottom: 12 }}>
        <h2>听法（只认一种）</h2>
        <div className="row" style={{ margin: 0 }}>
          {POLICIES.map((m) => (
            <button key={m} className={screen?.听法 === m ? "primary" : ""} onClick={() => setMode(m)}>
              {m}
            </button>
          ))}
        </div>
        <div className="muted" style={{ marginTop: 8 }}>
          当前听法：{screen?.听法 ?? "-"} · {screen?.听法旁注 ?? ""}
        </div>
      </div>

      <div className="grid">
        <div className="card"><h2>剩余秒</h2><div className="metric">{cool.remain_sec ?? "-"}</div></div>
        <div className="card"><h2>满额</h2><div className="metric">{cool.full_sec ?? "-"}</div></div>
        <div className="card"><h2>加压计数</h2><div className="metric">{cool.press_count ?? "-"}</div></div>
        <div className="card"><h2>最高℃</h2><div className="metric">{cool.max_c?.toFixed?.(1) ?? "-"}</div></div>
        <div className="card"><h2>档位</h2><div className="metric">{cool.tier ?? "-"}</div></div>
        <div className="card">
          <h2>温度动作旁证</h2>
          <div className="metric" style={{ fontSize: 22 }}>急冷 {cool.forced ?? "-"} · 风扇 {cool.fan ?? "-"}</div>
          <div className="muted">不进听法格</div>
        </div>
      </div>

      <div className="row">
        <input type="number" value={delta} onChange={(e) => setDelta(e.target.value)} />
        <button className="primary" onClick={press}>负载加压 · 抬温入口</button>
        <button onClick={half}>半截水位再热（加压未确认）</button>
        <input type="number" value={tickSec} onChange={(e) => setTickSec(e.target.value)} />
        <button onClick={tick}>再热后滴答</button>
        <button onClick={control}>静冷15甲 · 不加压旁证</button>
        <button onClick={loadAll}>刷新</button>
      </div>

      {last && (
        <div className="card" style={{ marginBottom: 12 }}>
          <h2>上一步回执 · {last.path}</h2>
          {last.结果 && <div className={String(last.结果).includes("成功") || last.核对 === "合听" ? "ok" : "bad"}>{last.结果}</div>}
          {last["抬温前剩余"] !== undefined && (
            <div className="muted">
              抬温前剩余 {last["抬温前剩余"]} → 抬温后剩余 {last["抬温后剩余"]} · 满额 {last["满额"]} · 最高 {Number(last["最高"]).toFixed(1)} · 档位 {last["档位"]}
            </div>
          )}
          {last.核对 && (
            <div className={last.核对 === "合听" || String(last.核对).includes("无抬温") ? "ok" : "bad"}>
              再热核：{last.核对} · 表内起点 {last["表内起点"]} · 滴答后 {last["滴答后剩余"]} · 应到 {last["应到"]}
            </div>
          )}
        </div>
      )}

      {latest && (
        <div className="card" style={{ marginBottom: 12 }}>
          <h2>本轮五格（进程重开后仍可读）</h2>
          <div className="grid">
            <div className="card"><h2>抬温前剩余</h2><div className="metric">{latest.remain_before}</div></div>
            <div className="card"><h2>抬温后剩余</h2><div className="metric">{latest.remain_after}</div></div>
            <div className="card"><h2>满额</h2><div className="metric">{latest.full_sec}</div></div>
            <div className="card"><h2>加压计数</h2><div className="metric">{latest.press_before} → {latest.press_after}</div></div>
            <div className="card"><h2>档名</h2><div className="metric">{latest.tier_before} → {latest.tier_after}</div></div>
          </div>
          <div className={flip.合听 === false ? "bad" : "ok"} style={{ marginTop: 8 }}>
            翻听核：{flip.结论}（{flip.上轮听法} → {flip.本轮听法}）
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 12 }}>
        <h2>再热抄本</h2>
        <table>
          <thead>
            <tr>
              <th>轮次</th><th>听法</th><th>确认</th><th>抬温前剩余</th><th>抬温后剩余</th>
              <th>满额</th><th>加压计数</th><th>最高前→后</th><th>档名前→后</th>
              <th>副芯旁读</th><th>剩余差</th><th>核对</th><th>时间</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.round}</td>
                <td>{r.mode}</td>
                <td>{r.ok}</td>
                <td>{r.remain_before}</td>
                <td>{r.remain_after}</td>
                <td>{r.full_sec}</td>
                <td>{r.press_before} → {r.press_after}</td>
                <td>{Number(r.max_before).toFixed(1)} → {Number(r.max_after).toFixed(1)}</td>
                <td>{r.tier_before} → {r.tier_after}</td>
                <td>{r.side_before} → {r.side_after}</td>
                <td>{r.remain_after - r.remain_before}</td>
                <td className={r.ok === "是" ? "ok" : "bad"}>{r.ok === "是" ? "已落抄本" : "未确认"}</td>
                <td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="grid">
        <div className="card">
          <h2>探温</h2>
          {(screen?.探温?.探头 || []).map((p) => (
            <div key={p.id} className="muted">{p.name}：{Number(p.celsius).toFixed(1)}℃</div>
          ))}
        </div>
        <div className="card">
          <h2>烫核旁读</h2>
          {(screen?.烫核旁读 || []).map((r) => (
            <div key={r.id} className="muted">{r.projection}</div>
          ))}
        </div>
      </div>

      <div className="card" style={{ marginTop: 12 }}>
        <h2>烫迹（加压行时间应能对上抄本）</h2>
        <table>
          <thead><tr><th>种类</th><th>详情</th><th>时间</th></tr></thead>
          <tbody>
            {(screen?.烫迹 || []).map((r) => (
              <tr key={r.id}><td>{r.kind}</td><td>{r.detail}</td><td>{r.at}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
