import { useEffect, useState } from "react";
import { api, StorageSummary } from "../api";
import { formatBytes, formatTime, sourceLabel } from "../utils";

export function StoragePage() {
  const [data, setData] = useState<StorageSummary | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function load() {
    setErr(null);
    try {
      setData(await api.storageSummary());
    } catch (e) {
      setErr(e instanceof Error ? e.message : "加载空间看板失败");
    }
  }

  useEffect(() => {
    load();
  }, []);

  function reveal(path: string) {
    api.revealFile(path).catch((e) => setErr(e.message));
  }

  return (
    <div className="page">
      <div className="page-header">
        <h1>空间看板（只读分析）</h1>
        <button className="btn" onClick={load}>
          刷新统计
        </button>
      </div>

      {err && <div className="banner-error">{err}</div>}
      {!data ? (
        <div className="muted">加载中…</div>
      ) : (
        <>
          <div className="stat-grid">
            <div className="stat-card">
              <div className="label">已索引文件数</div>
              <div className="value">{data.file_count.toLocaleString()}</div>
            </div>
            <div className="stat-card">
              <div className="label">总占用空间</div>
              <div className="value">{formatBytes(data.total_size)}</div>
            </div>
            <div className="stat-card">
              <div className="label">重复副本可释放</div>
              <div className="value">{formatBytes(data.total_wasted_size)}</div>
            </div>
            <div className="stat-card">
              <div className="label">重复内容组数</div>
              <div className="value">{data.duplicate_group_count}</div>
            </div>
          </div>

          <div className="two-col">
            <div className="card">
              <h2>按来源占用</h2>
              {data.by_source.length === 0 ? (
                <div className="muted">暂无数据</div>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>来源</th>
                      <th>文件数</th>
                      <th>占用</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.by_source.map((s) => (
                      <tr key={s.source}>
                        <td>{sourceLabel(s.source)}</td>
                        <td>{s.file_count}</td>
                        <td>{formatBytes(s.total_size)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="card">
              <h2>按扩展名占用（Top 20）</h2>
              {data.by_ext.length === 0 ? (
                <div className="muted">暂无数据</div>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>类型</th>
                      <th>文件数</th>
                      <th>占用</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.by_ext.map((e) => (
                      <tr key={e.ext}>
                        <td>{e.ext}</td>
                        <td>{e.file_count}</td>
                        <td>{formatBytes(e.total_size)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="card">
            <h2>重复内容组（按可节省空间排序）</h2>
            {data.duplicates.length === 0 ? (
              <div className="muted">未发现完全相同的重复文件。</div>
            ) : (
              data.duplicates.map((g) => (
                <div
                  key={g.hash}
                  style={{
                    border: "1px solid #eef0f4",
                    borderRadius: 8,
                    padding: 10,
                    marginBottom: 10,
                  }}
                >
                  <div className="row-inline" style={{ marginBottom: 6 }}>
                    <strong>{g.count} 份相同内容</strong>
                    <span className="muted">
                      单文件 {formatBytes(g.file_size)} · 多占 {formatBytes(g.wasted_size)}
                    </span>
                  </div>
                  <table>
                    <tbody>
                      {g.files.map((f) => (
                        <tr key={f.id}>
                          <td style={{ width: 90 }}>
                            <span className="badge">
                              {f.source_app ? sourceLabel(f.source_app) : f.root_label}
                            </span>
                          </td>
                          <td className="path-cell">{f.path}</td>
                          <td style={{ width: 90 }}>
                            <button
                              className="btn btn-sm"
                              disabled={!f.online}
                              onClick={() => reveal(f.path)}
                            >
                              定位
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))
            )}
          </div>

          <div className="card">
            <h2>大文件 Top 50</h2>
            {data.large_files.length === 0 ? (
              <div className="muted">暂无数据</div>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>文件名</th>
                    <th>大小</th>
                    <th>来源</th>
                    <th>路径</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.large_files.map((f) => (
                    <tr key={f.id}>
                      <td>{f.name}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{formatBytes(f.size)}</td>
                      <td>
                        <span className="badge">
                          {f.source_app ? sourceLabel(f.source_app) : f.root_label}
                        </span>
                      </td>
                      <td className="path-cell">{f.path}</td>
                      <td>
                        <button
                          className="btn btn-sm"
                          disabled={!f.online}
                          onClick={() => reveal(f.path)}
                        >
                          定位
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <div className="two-col">
            <div className="card">
              <h2>超过 90 天未修改的下载文件</h2>
              {data.old_downloads.length === 0 ? (
                <div className="muted">暂无数据</div>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>文件名</th>
                      <th>时间</th>
                      <th>大小</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.old_downloads.map((f) => (
                      <tr key={f.id}>
                        <td>{f.name}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{formatTime(f.mtime)}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{formatBytes(f.size)}</td>
                        <td>
                          <button
                            className="btn btn-sm"
                            disabled={!f.online}
                            onClick={() => reveal(f.path)}
                          >
                            定位
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="card">
              <h2>安装包与压缩包残留</h2>
              {data.installer_archives.length === 0 ? (
                <div className="muted">暂无数据</div>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>文件名</th>
                      <th>大小</th>
                      <th>来源</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.installer_archives.map((f) => (
                      <tr key={f.id}>
                        <td>{f.name}</td>
                        <td style={{ whiteSpace: "nowrap" }}>{formatBytes(f.size)}</td>
                        <td>
                          <span className="badge">
                            {f.source_app ? sourceLabel(f.source_app) : f.root_label}
                          </span>
                        </td>
                        <td>
                          <button
                            className="btn btn-sm"
                            disabled={!f.online}
                            onClick={() => reveal(f.path)}
                          >
                            定位
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
