# RQ5 asıl model: il rastgele etkili negatif binom karma model (glmmTMB) ve Moran's I (spdep).
# Girdi: data/processed/rq5_panel.csv (anitsayac.analysis.rq5 yazar; il-yıl toplu sayılar, kişisel veri yok).
# Çıktı: reports/rq5/rq5_glmm_coefficients_<tarih>.csv, rq5_moran_<tarih>.csv
#
# Model: cases ~ z(açıklayıcılar) + factor(year) + (1 | province) + offset(log(pop_female)), family = nbinom2.
# Sağlamlık: Poisson karma model; NB karma model + gözlem düzeyi rastgele etki yerine sıfır yığılması denetimi.
# Moran's I: komşuluk = il merkezleri arası (büyük daire) k-en yakın komşu, simetrikleştirilmiş (k = 5; duyarlılık
# k = 4, 6), satır standardize. spdep sf/GDAL gerektirdiği için kurulamadı; aynı formüller burada açıkça yazıldı
# (spdep::moran.mc, EBImoran.mc, localmoran ile eşdeğer; p = tek yönlü, 999 permütasyon).
#   1) Ham il oranı (2016-2025 toplam vaka / kadın nüfus-yılı)
#   2) Nüfusa göre düzeltilmiş oran: Assunção-Reis (1999) ampirik Bayes Moran's I
#   3) Karma modelin il rastgele etkileri (açıklayıcılar sonrası kalan mekânsal örüntü)
#
# Kullanım:  Rscript scripts/rq5_glmm.R

suppressPackageStartupMessages(library(glmmTMB))
NSIM <- 999

knn_weights <- function(lat, lon, k) {
  rad <- pi / 180
  d <- outer(seq_along(lat), seq_along(lat), function(i, j) {
    a <- sin((lat[j] - lat[i]) * rad / 2)^2 + cos(lat[i] * rad) * cos(lat[j] * rad) * sin((lon[j] - lon[i]) * rad / 2)^2
    2 * 6371 * asin(sqrt(a))
  })
  diag(d) <- Inf
  a <- matrix(0, length(lat), length(lat))
  for (i in seq_along(lat)) a[i, order(d[i, ])[1:k]] <- 1
  a <- pmax(a, t(a))  # simetrik
  a / rowSums(a)
}
moran_i <- function(z, w) { z <- z - mean(z); sum(z * (w %*% z)) / sum(z^2) }
moran_perm <- function(x, w) {
  obs <- moran_i(x, w)
  sims <- replicate(NSIM, moran_i(sample(x), w))
  c(I = obs, p = (sum(sims >= obs) + 1) / (NSIM + 1))
}
eb_moran_perm <- function(n, x, w) {  # Assunção & Reis (1999), spdep::EBImoran.mc ile aynı
  m <- length(n); b <- sum(n) / sum(x); r <- n / x
  s2 <- sum(x * (r - b)^2) / sum(x); a <- s2 - b / (sum(x) / m)
  if (a < 0) a <- b / (sum(x) / m)
  z <- (r - b) / sqrt(a + b / x)
  stat <- function(z) m * sum(z * (w %*% z)) / (sum(w) * sum(z^2))
  obs <- stat(z); sims <- replicate(NSIM, stat(sample(z)))
  c(I = obs, p = (sum(sims >= obs) + 1) / (NSIM + 1))
}
local_moran <- function(x, w) {  # yerel I ve koşullu permütasyonla tek yönlü p (|I| büyüklüğüne göre)
  z <- (x - mean(x)) / sd(x); m <- length(z)
  li <- z * as.vector(w %*% z)
  p <- sapply(seq_len(m), function(i) {
    nbr <- which(w[i, ] > 0)
    sims <- replicate(NSIM, z[i] * sum(w[i, nbr] * sample(z[-i], length(nbr))))
    (sum(abs(sims) >= abs(li[i])) + 1) / (NSIM + 1)
  })
  list(z = z, lag = as.vector(w %*% z), li = li, p = p)
}
set.seed(20261218)

panel <- read.csv("data/processed/rq5_panel.csv", fileEncoding = "UTF-8")
covs <- c("divorce_rate", "marriage_rate", "first_marriage_age_f", "schooling_years_f", "gdp_pc_index",
          "links_per_case")
for (v in covs) panel[[paste0("z_", v)]] <- as.numeric(scale(panel[[v]]))
panel$year <- factor(panel$year)
stamp <- format(Sys.Date(), "%Y%m%d")
dir.create("reports/rq5", showWarnings = FALSE, recursive = TRUE)

rhs <- paste(c(paste0("z_", covs), "year", "(1 | province)", "offset(log(pop_female))"), collapse = " + ")
f <- as.formula(paste("cases ~", rhs))
m_nb <- glmmTMB(f, data = panel, family = nbinom2)
m_po <- glmmTMB(f, data = panel, family = poisson)

tidy_irr <- function(m, name) {
  s <- summary(m)$coefficients$cond
  s <- s[paste0("z_", covs), , drop = FALSE]
  data.frame(model = name, term = covs, irr = exp(s[, 1]), ci_low = exp(s[, 1] - 1.96 * s[, 2]),
             ci_high = exp(s[, 1] + 1.96 * s[, 2]), p = s[, 4], row.names = NULL)
}
coefs <- rbind(tidy_irr(m_nb, "glmm_nb2_province_re"), tidy_irr(m_po, "glmm_poisson_province_re"))
fit <- data.frame(model = c("glmm_nb2_province_re", "glmm_poisson_province_re"), AIC = c(AIC(m_nb), AIC(m_po)),
                  province_sd = c(sqrt(VarCorr(m_nb)$cond$province[1]), sqrt(VarCorr(m_po)$cond$province[1])),
                  nb_theta = c(sigma(m_nb), NA), converged = c(m_nb$fit$convergence == 0, m_po$fit$convergence == 0))
write.csv(coefs, sprintf("reports/rq5/rq5_glmm_coefficients_%s.csv", stamp), row.names = FALSE)
write.csv(fit, sprintf("reports/rq5/rq5_glmm_fit_%s.csv", stamp), row.names = FALSE)

# --- Moran's I ---
prov <- aggregate(cbind(cases, pop_female) ~ province + lat + lon, data = panel, FUN = sum)
re <- ranef(m_nb)$cond$province
prov$re <- re[match(prov$province, rownames(re)), 1]
prov$rate <- prov$cases / prov$pop_female * 1e5

moran_rows <- list()
for (k in c(4, 5, 6)) {
  w <- knn_weights(prov$lat, prov$lon, k)
  r1 <- moran_perm(prov$rate, w); r2 <- eb_moran_perm(prov$cases, prov$pop_female, w); r3 <- moran_perm(prov$re, w)
  moran_rows[[length(moran_rows) + 1]] <- data.frame(
    k = k, measure = c("raw_rate", "eb_rate_assuncao_reis", "glmm_province_re"),
    moran_i = c(r1["I"], r2["I"], r3["I"]), p_perm = c(r1["p"], r2["p"], r3["p"]), row.names = NULL)
}
moran <- do.call(rbind, moran_rows)
write.csv(moran, sprintf("reports/rq5/rq5_moran_%s.csv", stamp), row.names = FALSE)

# Yerel kümeler (LISA, k = 5, ham oran): yalnız il adı ve küme türü
lm5 <- local_moran(prov$rate, knn_weights(prov$lat, prov$lon, 5))
quad <- ifelse(lm5$z > 0 & lm5$lag > 0, "yüksek-yüksek", ifelse(lm5$z < 0 & lm5$lag < 0, "düşük-düşük",
               ifelse(lm5$z > 0, "yüksek-düşük", "düşük-yüksek")))
lisa <- data.frame(province = prov$province, rate = prov$rate, local_i = lm5$li, p = lm5$p, quadrant = quad)
lisa$quadrant[lisa$p >= 0.05] <- "anlamsız"
write.csv(lisa, sprintf("reports/rq5/rq5_lisa_%s.csv", stamp), row.names = FALSE)

options(width = 200)
cat("NB karma model:\n"); print(coefs, digits = 3); print(fit, digits = 4)
cat("\nMoran's I:\n"); print(moran, digits = 3)
cat("\nLISA anlamlı kümeler (k=5, p<0,05):\n"); print(lisa[lisa$quadrant != "anlamsız", c("province", "rate", "quadrant")],
                                                     digits = 3, row.names = FALSE)

# --- Duyarlılık: 2010-2025, eksik il model çıkarımıyla dolu (anitsayac.analysis.rq5 --sensitivity yazar) ---
# GSYH ve eğitim 2016 öncesinde yok; aynı indirgenmiş model 2016-2025 asıl panelde de kurulup karşılaştırılır.
sens_path <- "data/processed/rq5_panel_2010.csv"
if (file.exists(sens_path)) {
  sens_covs <- c("divorce_rate", "marriage_rate", "first_marriage_age_f", "links_per_case")
  fit_reduced <- function(d, name) {
    for (v in sens_covs) d[[paste0("z_", v)]] <- as.numeric(scale(d[[v]]))
    d$year <- factor(d$year)
    rhs <- paste(c(paste0("z_", sens_covs), "year", "(1 | province)", "offset(log(pop_female))"), collapse = " + ")
    m <- glmmTMB(as.formula(paste("cases ~", rhs)), data = d, family = nbinom2)
    s <- summary(m)$coefficients$cond[paste0("z_", sens_covs), , drop = FALSE]
    data.frame(model = name, term = sens_covs, irr = exp(s[, 1]), ci_low = exp(s[, 1] - 1.96 * s[, 2]),
               ci_high = exp(s[, 1] + 1.96 * s[, 2]), p = s[, 4], n_obs = nrow(d), n_cases = sum(d$cases),
               converged = m$fit$convergence == 0, row.names = NULL)
  }
  sens <- read.csv(sens_path, fileEncoding = "UTF-8")
  base <- read.csv("data/processed/rq5_panel.csv", fileEncoding = "UTF-8")
  sens_coefs <- rbind(fit_reduced(base, "reduced_2016_2025_original"),
                      fit_reduced(sens, "reduced_2010_2025_extracted"),
                      fit_reduced(sens[sens$year >= 2016, ], "reduced_2016_2025_extracted"))
  sp <- aggregate(cbind(cases, pop_female) ~ province + lat + lon, data = sens, FUN = sum)
  sens_moran <- do.call(rbind, lapply(c(4, 5, 6), function(k) {
    w <- knn_weights(sp$lat, sp$lon, k)
    r1 <- moran_perm(sp$cases / sp$pop_female, w); r2 <- eb_moran_perm(sp$cases, sp$pop_female, w)
    data.frame(k = k, measure = c("raw_rate_2010_2025", "eb_rate_2010_2025"), moran_i = c(r1["I"], r2["I"]),
               p_perm = c(r1["p"], r2["p"]), row.names = NULL)
  }))
  write.csv(sens_coefs, sprintf("reports/rq5/rq5_sensitivity_coefficients_%s.csv", stamp), row.names = FALSE)
  write.csv(sens_moran, sprintf("reports/rq5/rq5_sensitivity_moran_%s.csv", stamp), row.names = FALSE)
  cat("\nDuyarlılık (indirgenmiş model):\n"); print(sens_coefs, digits = 3)
  cat("\nDuyarlılık Moran's I (2010-2025):\n"); print(sens_moran, digits = 3)
}
