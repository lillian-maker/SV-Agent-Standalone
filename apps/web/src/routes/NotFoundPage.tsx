import { Link } from "react-router-dom";

export function NotFoundPage() {
  return (
    <section className="page not-found-page">
      <h1>找不到该页面</h1>
      <p className="lede">
        访问的路径不存在或已移动。你可以返回工作台继续处理当前任务。
      </p>
      <div className="not-found-actions">
        <Link className="button button-primary" to="/video-projects">
          返回视频工作台
        </Link>
        <Link className="button button-secondary" to="/tasks">
          打开任务中心
        </Link>
        <Link className="button button-secondary" to="/products">
          查看商品事实
        </Link>
      </div>
    </section>
  );
}
