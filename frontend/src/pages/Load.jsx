import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Load() {
  const [data, setData] = useState(null);
  const [delta, setDelta] = useState(8);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/负载").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const run = async (path, body) => {
    setErr("");
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify(body) });
      setLast({ path, ...r });
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  return (
    <div>
      <h1>负载</h1>
      <p className="lead">
        加压抬温是再热的唯一入口；卸压只是降温，不得冒充抬温入口。抬温后温规可能推动档位，
        但档位变化另按探温与档位规则记录，不拿清秒或跳秒冒充已回全速。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="row">
        <input type="number" value={delta} onChange={(e) => setDelta(e.target.value)} />
        <button className="primary" onClick={() => run("/负载/加压", { delta_c: Number(delta) })}>加压（抬温入口）</button>
        <button onClick={() => run("/负载/卸压", { delta_c: Number(delta) })}>卸压（仅降温）</button>
        <button onClick={load}>刷新</button>
      </div>
      {last && (
        <div className="card">
          <h2>最近动作 · {last.path}</h2>
          {last.结果 && <div className={String(last.结果).includes("成功") ? "ok" : "bad"}>{last.结果}</div>}
          {last["听法"] && (
            <div className="muted">
              听法 {last.听法} · 抬温前剩余 {last["抬温前剩余"]} → 抬温后剩余 {last["抬温后剩余"]} · 满额 {last["满额"]} · 最高 {Number(last["最高"]).toFixed(1)} · 档位 {last["档位"]} · 加压计数 {last["加压计数"]}
            </div>
          )}
          {last["最高"] !== undefined && !last["听法"] && (
            <div className="muted">最高 {Number(last["最高"]).toFixed(1)} · 档位 {last["档位"]}（卸压不写听法）</div>
          )}
        </div>
      )}
      <div className="card">
        <h2>加压记录</h2>
        <table>
          <thead><tr><th>动作</th><th>Δ℃</th><th>结果</th><th>时间</th></tr></thead>
          <tbody>
            {(data?.记录 || []).map((r) => (
              <tr key={r.id}><td>{r.action}</td><td>{r.delta_c}</td><td>{r.result}</td><td>{r.at}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
