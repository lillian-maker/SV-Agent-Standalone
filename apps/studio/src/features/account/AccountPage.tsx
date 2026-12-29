import { useI18n } from "../../i18n/I18nContext";

export function AccountPage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("account.title")}</h1>
      <p>{t("account.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default AccountPage;
