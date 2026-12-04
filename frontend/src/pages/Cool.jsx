import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Cool() {
  const [data, setData] = useState(null);
  const [policy, setPolicy] = useState(null);
  const [sec, setSec] = useState(5);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");
  const load = async () => {
    try {
      const [c, p] = await Promise.all([api("/冷却"), api("/听法")]);
      setData(c);
      setPolicy(p);
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  useEffect(() => { load(); }, []);
  const tick = async () => {
    setErr("");
    try {
      const r = await api("/冷却/滴答", { method: "POST", body: JSON.stringify({ seconds: Number(sec) }) });
      setLast(r);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  const setMode = async (mode) => {
    setErr("");
    try {
      await api("/听法", { method: "POST", body: JSON.stringify({ mode }) });
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  const c = data?.冷却 || {};
  return (
    <div>
      <h1>冷却</h1>
      <p className="lead">
        冷却剩余秒走完，且温度够低时，才可能自动回到全速。再热抬温时剩余秒只按一种听法结算，
        不会既清零重计又从旧剩余滴。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        <div className="card"><h2>剩余秒</h2><div className="metric">{c.remain_sec ?? "-"}</div></div>
        <div className="card"><h2>满额</h2><div className="metric">{policy?.满额 ?? "-"}</div></div>
        <div className="card"><h2>听法</h2><div className="metric" style={{ fontSize: 22 }}>{policy?.听法 ?? "-"}</div></div>
      </div>
      <div className="row">
        {["清零重计", "接着原剩余"].map((m) => (
          <button key={m} className={policy?.听法 === m ? "primary" : ""} onClick={() => setMode(m)}>{m}</button>
        ))}
      </div>
      <div className="muted">{policy?.旁注 ?? ""}</div>
      <div className="grid" style={{ marginTop: 12 }}>
        <div className="card"><h2>急冷标记（温度旁证）</h2><div className="metric">{c.forced ?? "-"}</div></div>
        <div className="card"><h2>风扇（温度旁证）</h2><div className="metric">{c.fan ?? "-"}</div></div>
      </div>
      <div className="row">
        <input type="number" value={sec} onChange={(e) => setSec(e.target.value)} />
        <button className="primary" onClick={tick}>冷却滴答</button>
        <button onClick={load}>刷新</button>
      </div>
      {last?.再热核?.有再热抄本 && (
        <div className="card">
          <h2>再热后滴答核</h2>
          <div className={last.再热核.核对 === "合听" ? "ok" : "bad"}>
            听法 {last.再热核.听法} · 表内起点 {last.再热核.表内起点} · 滴答后 {last.再热核.滴答后剩余} · 应到 {last.再热核.应到}
          </div>
          <div className="muted">旧剩余抄本 {last.再热核.旧剩余抄本} · 抬温后剩余抄本 {last.再热核.抬温后剩余抄本}</div>
        </div>
      )}
    </div>
  );
}
