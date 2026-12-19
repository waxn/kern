plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "app.kern"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.kern"
        minSdk = 26
        targetSdk = 35
        versionCode = 25
        versionName = "1.23.1"
    }

    // Two apps from one codebase: Kern (everything) and Kern Mail (mail only, with
    // instant notifications; tasks and notes it makes open in Kern).
    flavorDimensions += "app"
    productFlavors {
        create("kern") {
            dimension = "app"
            applicationId = "app.kern"
            buildConfigField("boolean", "MAIL_APP", "false")
            buildConfigField("String", "OTHER_APP", "\"app.kern.mail\"")
        }
        create("mail") {
            dimension = "app"
            applicationId = "app.kern.mail"
            buildConfigField("boolean", "MAIL_APP", "true")
            buildConfigField("String", "OTHER_APP", "\"app.kern\"")
        }
    }

    // One permanent key for every release, so phones (and Obtainium) can update in place:
    // Android refuses an update signed with a different key. CI supplies it through these
    // environment variables; without them (local builds, forks) release falls back to the debug key.
    val releaseKeystore = System.getenv("KERN_KEYSTORE_FILE")?.takeIf { file(it).exists() }
    if (releaseKeystore != null) {
        signingConfigs {
            create("release") {
                storeFile = file(releaseKeystore)
                storePassword = System.getenv("KERN_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("KERN_KEY_ALIAS")
                keyPassword = System.getenv("KERN_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName(if (releaseKeystore != null) "release" else "debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
        freeCompilerArgs += listOf(
            "-opt-in=androidx.compose.material3.ExperimentalMaterial3Api",
            "-opt-in=androidx.compose.foundation.ExperimentalFoundationApi",
            "-opt-in=androidx.compose.foundation.layout.ExperimentalLayoutApi",
            "-opt-in=androidx.compose.ui.text.ExperimentalTextApi",
        )
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.compose.animation:animation")
    debugImplementation("androidx.compose.ui:ui-tooling")

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.navigation:navigation-compose:2.8.5")
    implementation("androidx.work:work-runtime-ktx:2.10.0")
    implementation("androidx.glance:glance-appwidget:1.1.1")
    implementation("androidx.glance:glance-material3:1.1.1")
    implementation("androidx.browser:browser:1.8.0")

    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("io.coil-kt:coil-compose:2.7.0")

    testImplementation("junit:junit:4.13.2")
}
