import type { MetadataRoute } from "next";

export default function robots(): MetadataRoute.Robots {
  const siteUrl = process.env.NEXT_PUBLIC_SITE_URL || "https://www.dansk-ecykling.dk";
  return {
    rules: [
      {
        userAgent: "*",
        allow: [
          "/",
          "/info",
          "/llms.txt",
          "/nyheder",
          "/point",
          "/verification",
          "/historik",
          "/register",
          "/datapolitik",
          "/offentliggoerelse",
        ],
        disallow: ["/admin", "/live", "/api", "/consent", "/results", "/schedule", "/participants", "/riders", "/stats"],
      },
    ],
    sitemap: `${siteUrl}/sitemap.xml`,
  };
}
